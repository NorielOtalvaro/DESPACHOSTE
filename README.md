# Historial de pedidos

Aplicación mínima en Python estándar + SQLite para registrar pedidos como eventos históricos:

- al iniciar un pedido, guarda timestamp de inicio;
- al finalizarlo, guarda timestamp de fin y calcula la duración automáticamente;
- permite consultar pedidos por número;
- expone historial y filtro por responsable;
- evita por completo cronómetros en vivo o timers activos.

## Ejecutar

```bash
python3 app.py
```

## Endpoints

- `POST /api/pedidos/iniciar`
- `POST /api/pedidos/<numero_pedido>/finalizar`
- `GET /api/pedidos/<numero_pedido>`
- `GET /api/pedidos?responsable=Ana`
- `GET /` vista HTML con búsqueda e historial
