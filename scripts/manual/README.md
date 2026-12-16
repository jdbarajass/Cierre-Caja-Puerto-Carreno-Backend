# Scripts de prueba manual

Llaman a un servidor **real** (local o desplegado) con un usuario real. No son tests de pytest (por eso no viven en `tests/` ni se llaman `test_*.py`).

```bash
# Con el backend corriendo (por defecto http://localhost:5000)
python scripts/manual/check_analytics_endpoints.py
python scripts/manual/check_size_analysis.py
python scripts/manual/check_product_sizes_simple.py
```

Credenciales: variables `KOAJ_API_URL`, `KOAJ_TEST_EMAIL`, `KOAJ_TEST_PASSWORD`; si faltan, se piden por consola. **Nunca** escribirlas en el código.

## Crear prendas nuevas en Alegra (ambas tiendas)

```bash
python scripts/manual/crear_items_alegra.py            # simulación: muestra qué crearía
python scripts/manual/crear_items_alegra.py --aplicar  # crea lo que falte
```

Sigue el protocolo de KOAJ (ítem con variantes, atributo con el mismo nombre, código `10 + depto + prenda + precio + talla` al final del nombre, cantidades en 0). Lo que ya existe no se repite. Pide `ALEGRA_USER_<TIENDA>` / `ALEGRA_PASS_<TIENDA>` (correo + token de API de Alegra). Para otras prendas, editar la lista `ITEMS`.
