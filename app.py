from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server
from wsgiref.util import setup_testing_defaults

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "instance" / "pedidos.sqlite3"


class PedidosApp:
    def __init__(self, database_path: str | None = None):
        self.database_path = database_path or str(DEFAULT_DB_PATH)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    def __call__(self, environ, start_response):
        setup_testing_defaults(environ)
        method = environ["REQUEST_METHOD"].upper()
        path = environ.get("PATH_INFO", "")
        query = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
        body = self._read_body(environ)

        try:
            if method == "GET" and path == "/":
                return self._html_response(start_response, self.render_index(query))
            if method == "POST" and path == "/api/pedidos/iniciar":
                return self._json_response(start_response, *self.iniciar_pedido(body))
            if method == "GET" and path == "/api/pedidos":
                return self._json_response(start_response, *self.historial_pedidos(query))
            if path.startswith("/api/pedidos/"):
                suffix = path.removeprefix("/api/pedidos/")
                if method == "GET":
                    return self._json_response(start_response, *self.consultar_pedido(suffix))
                if method == "POST" and suffix.endswith("/finalizar"):
                    numero_pedido = suffix.removesuffix("/finalizar").rstrip("/")
                    return self._json_response(start_response, *self.finalizar_pedido(numero_pedido, body))

            return self._json_response(start_response, 404, {"error": "Ruta no encontrada"})
        except ValueError as exc:
            return self._json_response(start_response, 400, {"error": str(exc)})

    def _read_body(self, environ) -> dict[str, Any]:
        length = int(environ.get("CONTENT_LENGTH") or 0)
        raw = environ["wsgi.input"].read(length) if length > 0 else b""
        if not raw:
            return {}
        try:
            return json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise ValueError("JSON inválido") from exc

    def _json_response(self, start_response, status_code: int, payload: dict[str, Any]):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        start_response(
            f"{status_code} {self._status_text(status_code)}",
            [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body)))],
        )
        return [body]

    def _html_response(self, start_response, html: str):
        body = html.encode("utf-8")
        start_response(
            "200 OK",
            [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(body)))],
        )
        return [body]

    def _status_text(self, status_code: int) -> str:
        return {
            200: "OK",
            201: "Created",
            400: "Bad Request",
            404: "Not Found",
            409: "Conflict",
        }.get(status_code, "OK")

    def get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database_path)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self) -> None:
        with self.get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pedidos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    numero_pedido TEXT NOT NULL UNIQUE,
                    responsable TEXT NOT NULL,
                    inicio_timestamp TEXT NOT NULL,
                    fin_timestamp TEXT,
                    total_segundos INTEGER,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def iniciar_pedido(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        numero_pedido = (payload.get("numero_pedido") or "").strip()
        responsable = (payload.get("responsable") or "").strip()
        inicio = parse_timestamp(payload.get("inicio")) or utc_now_iso()

        if not numero_pedido or not responsable:
            return 400, {"error": "numero_pedido y responsable son obligatorios"}

        with self.get_connection() as conn:
            try:
                conn.execute(
                    "INSERT INTO pedidos (numero_pedido, responsable, inicio_timestamp) VALUES (?, ?, ?)",
                    (numero_pedido, responsable, inicio),
                )
            except sqlite3.IntegrityError:
                return 409, {"error": "El pedido ya existe"}

        return 201, self.serialize_order(self.get_order_by_number(numero_pedido))

    def finalizar_pedido(self, numero_pedido: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        fin = parse_timestamp(payload.get("fin")) or utc_now_iso()
        pedido = self.get_order_by_number(numero_pedido)

        if pedido is None:
            return 404, {"error": "Pedido no encontrado"}
        if pedido["fin_timestamp"]:
            return 409, {"error": "El pedido ya fue finalizado"}

        inicio_dt = datetime.fromisoformat(pedido["inicio_timestamp"])
        fin_dt = datetime.fromisoformat(fin)
        total_segundos = int((fin_dt - inicio_dt).total_seconds())
        if total_segundos < 0:
            return 400, {"error": "La fecha de finalización no puede ser anterior al inicio"}

        with self.get_connection() as conn:
            conn.execute(
                "UPDATE pedidos SET fin_timestamp = ?, total_segundos = ? WHERE numero_pedido = ?",
                (fin, total_segundos, numero_pedido),
            )

        return 200, self.serialize_order(self.get_order_by_number(numero_pedido))

    def consultar_pedido(self, numero_pedido: str) -> tuple[int, dict[str, Any]]:
        pedido = self.get_order_by_number(numero_pedido)
        if pedido is None:
            return 404, {"error": "Pedido no encontrado"}
        return 200, self.serialize_order(pedido)

    def historial_pedidos(self, query: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
        responsable = (first(query.get("responsable")) or "").strip() or None
        pedidos = [self.serialize_order(row) for row in self.list_orders(responsable)]
        return 200, {
            "filtro_responsable": responsable,
            "total": len(pedidos),
            "pedidos": pedidos,
        }

    def get_order_by_number(self, numero_pedido: str) -> sqlite3.Row | None:
        with self.get_connection() as conn:
            return conn.execute(
                "SELECT * FROM pedidos WHERE numero_pedido = ?",
                (numero_pedido,),
            ).fetchone()

    def list_orders(self, responsable: str | None = None) -> list[sqlite3.Row]:
        query = "SELECT * FROM pedidos"
        params: tuple[Any, ...] = ()
        if responsable:
            query += " WHERE responsable = ?"
            params = (responsable,)
        query += " ORDER BY datetime(inicio_timestamp) DESC, id DESC"
        with self.get_connection() as conn:
            return conn.execute(query, params).fetchall()

    def list_responsables(self) -> list[str]:
        with self.get_connection() as conn:
            rows = conn.execute("SELECT DISTINCT responsable FROM pedidos ORDER BY responsable ASC").fetchall()
        return [row[0] for row in rows]

    def serialize_order(self, row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            raise ValueError("Pedido no encontrado")
        total_segundos = row["total_segundos"]
        return {
            "numero_pedido": row["numero_pedido"],
            "responsable": row["responsable"],
            "hora_inicio": row["inicio_timestamp"],
            "hora_finalizacion": row["fin_timestamp"],
            "tiempo_total_segundos": total_segundos,
            "tiempo_total_preparacion": format_duration(total_segundos),
        }

    def render_index(self, query: dict[str, list[str]]) -> str:
        numero = (first(query.get("numero")) or "").strip()
        responsable = (first(query.get("responsable")) or "").strip()
        pedido = self.get_order_by_number(numero) if numero else None
        pedidos = self.list_orders(responsable or None)
        responsables = self.list_responsables()

        pedido_html = ""
        if numero:
            if pedido:
                pedido_serializado = self.serialize_order(pedido)
                pedido_html = f"""
                <table>
                  <tr><th>Número de pedido</th><td>{escape(pedido_serializado['numero_pedido'])}</td></tr>
                  <tr><th>Responsable</th><td>{escape(pedido_serializado['responsable'])}</td></tr>
                  <tr><th>Hora de inicio</th><td>{escape(pedido_serializado['hora_inicio'])}</td></tr>
                  <tr><th>Hora de finalización</th><td>{escape(pedido_serializado['hora_finalizacion'] or 'Pendiente')}</td></tr>
                  <tr><th>Tiempo total de preparación</th><td>{escape(pedido_serializado['tiempo_total_preparacion'] or 'Pendiente')}</td></tr>
                </table>
                """
            else:
                pedido_html = "<p>No se encontró el pedido solicitado.</p>"

        filas = "".join(
            f"<tr><td>{escape(row['numero_pedido'])}</td><td>{escape(row['responsable'])}</td><td>{escape(row['inicio_timestamp'])}</td><td>{escape(row['fin_timestamp'] or 'Pendiente')}</td><td>{escape(format_duration(row['total_segundos']) or 'Pendiente')}</td></tr>"
            for row in pedidos
        ) or '<tr><td colspan="5">No hay pedidos registrados.</td></tr>'

        opciones = ['<option value="">Todos los responsables</option>']
        for item in responsables:
            selected = " selected" if responsable == item else ""
            opciones.append(f'<option value="{escape(item)}"{selected}>{escape(item)}</option>')

        return f"""<!doctype html>
<html lang="es">
  <head>
    <meta charset="utf-8">
    <title>Historial de pedidos</title>
    <style>
      body {{ font-family: Arial, sans-serif; margin: 2rem; color: #1f2937; }}
      h1, h2 {{ margin-bottom: 0.5rem; }}
      form {{ display: flex; gap: 0.75rem; flex-wrap: wrap; margin-bottom: 1.5rem; }}
      input, select, button {{ padding: 0.65rem 0.75rem; font-size: 1rem; }}
      button {{ background: #1d4ed8; color: white; border: none; border-radius: 0.35rem; cursor: pointer; }}
      table {{ width: 100%; border-collapse: collapse; margin-top: 1rem; }}
      th, td {{ border: 1px solid #d1d5db; padding: 0.75rem; text-align: left; }}
      th {{ background: #eff6ff; }}
      .card {{ border: 1px solid #d1d5db; border-radius: 0.5rem; padding: 1rem; margin-bottom: 1.5rem; background: #f9fafb; }}
      .muted {{ color: #6b7280; }}
    </style>
  </head>
  <body>
    <h1>Base histórica de pedidos</h1>
    <p class="muted">Sin cronómetro en vivo: solo timestamps persistidos en base de datos.</p>

    <div class="card">
      <h2>Buscar pedido por número</h2>
      <form method="get" action="/">
        <input type="text" name="numero" value="{escape(numero)}" placeholder="Número de pedido">
        <select name="responsable">
          {''.join(opciones)}
        </select>
        <button type="submit">Buscar / filtrar</button>
      </form>
      {pedido_html}
    </div>

    <div class="card">
      <h2>Historial de pedidos{' — ' + escape(responsable) if responsable else ''}</h2>
      <table>
        <thead>
          <tr>
            <th>Número de pedido</th>
            <th>Responsable</th>
            <th>Hora de inicio</th>
            <th>Hora de finalización</th>
            <th>Total</th>
          </tr>
        </thead>
        <tbody>{filas}</tbody>
      </table>
    </div>
  </body>
</html>"""


def first(values: Iterable[str] | None) -> str | None:
    if not values:
        return None
    for value in values:
        return value
    return None


def parse_timestamp(value: str | None) -> str | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def format_duration(total_segundos: int | None) -> str | None:
    if total_segundos is None:
        return None
    horas, restante = divmod(total_segundos, 3600)
    minutos, segundos = divmod(restante, 60)
    return f"{horas:02d}:{minutos:02d}:{segundos:02d}"


app = PedidosApp()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    with make_server("0.0.0.0", port, app) as server:
        print(f"Servidor listo en http://0.0.0.0:{port}")
        server.serve_forever()
