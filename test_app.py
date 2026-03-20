import io
import json
import os
import tempfile
import unittest
from wsgiref.util import setup_testing_defaults

from app import PedidosApp


class WSGITestClient:
    def __init__(self, app):
        self.app = app

    def open(self, path, method="GET", json_body=None):
        body = b""
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
        environ = {}
        setup_testing_defaults(environ)
        environ["REQUEST_METHOD"] = method
        if "?" in path:
            environ["PATH_INFO"], environ["QUERY_STRING"] = path.split("?", 1)
        else:
            environ["PATH_INFO"] = path
            environ["QUERY_STRING"] = ""
        environ["CONTENT_LENGTH"] = str(len(body))
        environ["CONTENT_TYPE"] = "application/json"
        environ["wsgi.input"] = io.BytesIO(body)

        captured = {}

        def start_response(status, headers):
            captured["status"] = status
            captured["headers"] = headers

        chunks = self.app(environ, start_response)
        response_body = b"".join(chunks)
        status_code = int(captured["status"].split()[0])
        return status_code, dict(captured["headers"]), response_body

    def get_json(self, path):
        status, headers, body = self.open(path, method="GET")
        return status, headers, json.loads(body.decode("utf-8"))

    def post_json(self, path, payload):
        status, headers, body = self.open(path, method="POST", json_body=payload)
        return status, headers, json.loads(body.decode("utf-8"))


class PedidosAppTestCase(unittest.TestCase):
    def setUp(self):
        self.db_file = tempfile.NamedTemporaryFile(delete=False)
        self.db_file.close()
        self.app = PedidosApp(self.db_file.name)
        self.client = WSGITestClient(self.app)

    def tearDown(self):
        if os.path.exists(self.db_file.name):
            os.unlink(self.db_file.name)

    def test_iniciar_y_finalizar_pedido_calcula_duracion(self):
        status, _, payload = self.client.post_json(
            "/api/pedidos/iniciar",
            {
                "numero_pedido": "P-100",
                "responsable": "Ana",
                "inicio": "2026-03-20T10:00:00+00:00",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(payload["numero_pedido"], "P-100")

        status, _, payload = self.client.post_json(
            "/api/pedidos/P-100/finalizar",
            {"fin": "2026-03-20T10:15:30+00:00"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["tiempo_total_segundos"], 930)
        self.assertEqual(payload["tiempo_total_preparacion"], "00:15:30")

    def test_consulta_por_numero_muestra_campos_requeridos(self):
        self.client.post_json(
            "/api/pedidos/iniciar",
            {
                "numero_pedido": "P-200",
                "responsable": "Luis",
                "inicio": "2026-03-20T11:00:00+00:00",
            },
        )
        self.client.post_json(
            "/api/pedidos/P-200/finalizar",
            {"fin": "2026-03-20T11:05:00+00:00"},
        )

        status, _, payload = self.client.get_json("/api/pedidos/P-200")
        self.assertEqual(status, 200)
        self.assertEqual(payload["numero_pedido"], "P-200")
        self.assertEqual(payload["responsable"], "Luis")
        self.assertEqual(payload["hora_inicio"], "2026-03-20T11:00:00+00:00")
        self.assertEqual(payload["hora_finalizacion"], "2026-03-20T11:05:00+00:00")
        self.assertEqual(payload["tiempo_total_preparacion"], "00:05:00")

    def test_historial_filtra_por_responsable(self):
        self.client.post_json(
            "/api/pedidos/iniciar",
            {
                "numero_pedido": "P-300",
                "responsable": "Ana",
                "inicio": "2026-03-20T12:00:00+00:00",
            },
        )
        self.client.post_json(
            "/api/pedidos/iniciar",
            {
                "numero_pedido": "P-301",
                "responsable": "Carlos",
                "inicio": "2026-03-20T12:10:00+00:00",
            },
        )

        status, _, payload = self.client.get_json("/api/pedidos?responsable=Ana")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["pedidos"][0]["numero_pedido"], "P-300")
        self.assertEqual(payload["pedidos"][0]["responsable"], "Ana")

    def test_vista_html_muestra_historial_y_busqueda(self):
        self.client.post_json(
            "/api/pedidos/iniciar",
            {
                "numero_pedido": "P-400",
                "responsable": "Marta",
                "inicio": "2026-03-20T13:00:00+00:00",
            },
        )
        self.client.post_json(
            "/api/pedidos/P-400/finalizar",
            {"fin": "2026-03-20T13:07:00+00:00"},
        )

        status, headers, body = self.client.open("/?numero=P-400&responsable=Marta")
        html = body.decode("utf-8")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertIn("P-400", html)
        self.assertIn("Marta", html)
        self.assertIn("00:07:00", html)


if __name__ == "__main__":
    unittest.main()
