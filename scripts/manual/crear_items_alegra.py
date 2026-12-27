"""
Crea en Alegra (Carreño y Primavera) prendas nuevas con el protocolo de KOAJ.

Protocolo (copiado de los ítems reales, verificado el 2026-11-26):
  - Ítem padre (variantParent) "PRENDA PRECIO", sin referencia, precio General.
  - Un atributo de variante con el MISMO nombre del ítem; cada opción es el
    código de la prenda.
  - Cada variante queda "PRENDA PRECIO / CÓDIGO", costo = precio, cantidad 0,
    bodega por defecto (Principal).
  - Código = 10 + DEPARTAMENTO (51 H, 52 M, 53 niño, 54 niña) + CÓDIGO DE
    PRENDA (opcional) + PRECIO + TALLA (ver app/services/sku_parser.py).
  - Categoría de ítem y cuentas contables: las de un ítem hermano de la misma
    tienda (los ids cambian entre tiendas).

Uso (desde la carpeta del backend):
  python scripts/manual/crear_items_alegra.py            # simulación: no crea nada
  python scripts/manual/crear_items_alegra.py --aplicar  # crea lo que falte
  Opcional: --tienda=CARRENO  --solo="POLO MUJER 79900"  (para probar con uno)

Credenciales: ALEGRA_USER_<TIENDA> / ALEGRA_PASS_<TIENDA> (correo + TOKEN de API
de Alegra, no la contraseña web; Alegra → Configuración → Integraciones → API).
Si faltan, se piden por consola. Nunca escribirlas en el código.

Es seguro repetirlo: lo que ya existe (mismo nombre) no se vuelve a crear.
"""
import getpass
import os
import sys

import requests

BASE_URL = os.getenv('ALEGRA_API_BASE_URL', 'https://api.alegra.com/api/v1').rstrip('/')
STORES = ['CARRENO', 'PRIMAVERA']

ALPHA = [('XS', '1'), ('S', '2'), ('M', '3'), ('L', '4'), ('XL', '5')]


def even(a, b):
    return [(str(n), str(n)) for n in range(a, b + 1, 2)]


# name, precio, prefijo del código (10 + depto + prenda), tallas, ítems de referencia
ITEMS = [
    {'name': 'JEAN HOMBRE 139900', 'price': 139900, 'prefix': '1051',
     'sizes': even(28, 38), 'refs': ['JEAN HOMBRE 139900', 'JEAN HOMBRE ']},
    {'name': 'JEAN MUJER 139900', 'price': 139900, 'prefix': '1052',
     'sizes': even(4, 18), 'refs': ['JEAN MUJER 109900', 'JEAN MUJER 99900']},
    {'name': 'GORRA NIÑOS 29900', 'price': 29900, 'prefix': '105350',
     'sizes': [('ÚNICA', '')], 'refs': ['GORRA 34900', 'GORRA 39900', 'GORRA ']},
    {'name': 'POLO MUJER 79900', 'price': 79900, 'prefix': '10521',
     'sizes': ALPHA, 'refs': ['POLO MUJER 59900', 'POLO MUJER ']},
    {'name': 'JOGGER HOMBRE 119900', 'price': 119900, 'prefix': '105116',
     'sizes': even(28, 38), 'refs': ['JOGGER HOMBRE 149900', 'JOGGER HOMBRE 89900', 'JOGGER HOMBRE ']},
    {'name': 'POLO MUJER 89900', 'price': 89900, 'prefix': '10521',
     'sizes': ALPHA, 'refs': ['POLO MUJER 59900', 'POLO MUJER ']},
    # Gorra de adulto: sin departamento (10 + 50 + precio), igual que 34900 y 39900.
    {'name': 'GORRA 44900', 'price': 44900, 'prefix': '1050',
     'sizes': [('ÚNICA', '')], 'refs': ['GORRA 39900', 'GORRA 34900']},
    # Bermuda de mujer: prenda 74 y el precio va sin el último cero (igual que 119900).
    {'name': 'BERMUDA MUJER 109900', 'price': 109900, 'code_price': 10990, 'prefix': '105274',
     'sizes': [(str(n), str(n)) for n in (4, 5, 6, 8, 10, 12, 14, 16, 18)],
     'refs': ['BERMUDA MUJER 119900']},
]


def as_id(v):
    """Los ids de Alegra son números en unas cuentas y UUID en otras (Primavera)."""
    v = str(v)
    return int(v) if v.isdigit() else v


def codes_for(spec):
    return [(size, f"{spec['prefix']}{spec.get('code_price', spec['price'])}{tail}") for size, tail in spec['sizes']]


class Alegra:
    def __init__(self, store):
        self.store = store
        user = os.getenv(f'ALEGRA_USER_{store}') or input(f'[{store}] Correo de Alegra: ').strip()
        token = os.getenv(f'ALEGRA_PASS_{store}') or getpass.getpass(f'[{store}] Token de API (no se ve): ')
        self.s = requests.Session()
        self.s.auth = (user, token)
        self.s.headers['Accept'] = 'application/json'

    def get(self, path, **params):
        r = self.s.get(f'{BASE_URL}{path}', params=params, timeout=60)
        r.raise_for_status()
        return r.json()

    def _send(self, method, path, body):
        r = self.s.request(method, f'{BASE_URL}{path}', json=body, timeout=60)
        if r.status_code >= 400:
            raise RuntimeError(f'{method} {path} -> {r.status_code}: {r.text[:500]}')
        return r.json()

    def post(self, path, body):
        return self._send('POST', path, body)

    def put(self, path, body):
        return self._send('PUT', path, body)

    def parents_named(self, text):
        """Ítems padre (variantParent) cuyo nombre contiene `text`."""
        out, start = [], 0
        while True:
            page = self.get('/items', name=text.strip(), start=start, limit=30)
            page = page.get('data', page) if isinstance(page, dict) else page
            out += [i for i in page if i.get('type') == 'variantParent']
            if len(page) < 30:
                return out
            start += 30

    def find_parent(self, name):
        return next((i for i in self.parents_named(name) if i['name'].strip().upper() == name.upper()), None)

    def find_reference(self, refs):
        for ref in refs:
            if ref.endswith(' '):
                cands = [i for i in self.parents_named(ref) if i['name'].upper().startswith(ref.upper())]
                hit = cands[0] if cands else None
            else:
                hit = self.find_parent(ref)
            if hit:
                return self.get(f"/items/{hit['id']}", fields='itemVariants,variantAttributes')
        return None

    def find_attribute(self, name):
        start = 0
        while True:
            page = self.get('/variant-attributes', start=start, limit=30)
            page = page.get('data', page) if isinstance(page, dict) else page
            for a in page:
                if a['name'].strip().upper() == name.upper():
                    return a
            if len(page) < 30:
                return None
            start += 30

    def default_warehouse(self):
        whs = self.get('/warehouses')
        whs = whs.get('data', whs) if isinstance(whs, dict) else whs
        return next((w for w in whs if w.get('isDefault')), whs[0])


def wrong_costs(item, cost):
    """Variantes cuyo costo no quedó en `cost`."""
    return [v['name'] for v in item.get('itemVariants', [])
            if float((v.get('inventory') or {}).get('unitCost') or 0) != float(cost)]


def set_cost(api, item_id, body, cost):
    """Fija el costo de un ítem recién creado (cantidades en 0).

    Al crear, Alegra ignora el `unitCost` de las variantes y lo deja en 0; solo
    lo toma del padre (`inventory.unitCost`) al editar, que es lo que envía el
    formulario web. Las variantes van con su id para que no se dupliquen.
    """
    item = api.get(f'/items/{item_id}', fields='itemVariants,variantAttributes')
    attr = item['variantAttributes'][0]
    option_ids = {o['value']: o['id'] for o in attr['options']}
    variants = []
    for v in item['itemVariants']:
        code = v['name'].rsplit(' / ', 1)[1]
        variants.append({
            'id': as_id(v['id']),
            'status': 'active',
            'variantAttributes': [{'id': as_id(attr['id']), 'options': [{'id': as_id(option_ids[code])}]}],
            'inventory': {'warehouses': [
                {'id': as_id(w['id']), 'initialQuantity': 0, 'minQuantity': 0, 'maxQuantity': 0}
                for w in v['inventory']['warehouses']]},
        })
    api.put(f'/items/{item_id}', {**body, 'inventory': {'unit': 'unit', 'unitCost': cost},
                                  'itemVariants': variants})


def plan_item(api, spec, warehouse, apply):
    name = spec['name']
    codes = codes_for(spec)
    existing = api.find_parent(name)
    if existing:
        full = api.get(f"/items/{existing['id']}", fields='itemVariants')
        have = sorted(v['name'] for v in full.get('itemVariants', []))
        print(f'  = YA EXISTE  {name} (id {existing["id"]}), {len(have)} variantes:')
        for v in have:
            print(f'        {v}')
        return

    ref = api.find_reference(spec['refs'])
    if not ref:
        print(f'  ! SIN REFERENCIA para {name}: no se crea (revisar a mano).')
        return
    ref_var = (ref.get('itemVariants') or [{}])[0]
    item_cat = ref.get('itemCategory') or ref_var.get('itemCategory')
    accounting = ref_var.get('accounting') or {}

    print(f'  + CREAR      {name}  (copia de "{ref["name"]}", categoría {item_cat and item_cat.get("name")})')
    for size, code in codes:
        print(f'        {name} / {code}   talla {size}')
    if not apply:
        return

    attr = api.find_attribute(name)
    wanted = [c for _, c in codes]
    if attr:
        missing = [c for c in wanted if c not in {o['value'] for o in attr.get('options', [])}]
        if missing:
            raise RuntimeError(f'El atributo "{name}" ya existe con otras opciones (faltan {missing}); revisar a mano.')
    else:
        attr = api.post('/variant-attributes', {
            'name': name, 'status': 'active', 'options': [{'value': c} for c in wanted]})
    opt_ids = [{'id': as_id(o['id'])} for o in attr['options'] if o['value'] in wanted]

    # La lista de precios "General" tiene otro id en cada tienda: la del hermano.
    main_price = next((pl for pl in ref.get('price', []) if pl.get('main')), (ref.get('price') or [{}])[0])
    price = [{'idPriceList': as_id(main_price.get('idPriceList', 1)), 'price': spec['price']}]

    body = {
        'name': name,
        'type': 'variantParent',
        'price': price,
        'tax': [],
        'variantAttributes': [{'id': as_id(attr['id']), 'options': opt_ids}],
        # Alegra: "un item con variantes no puede ser inventariable"; el padre
        # solo lleva la unidad y el inventario va en cada variante.
        'inventory': {'unit': 'unit'},
        'itemVariants': [{
            'price': price,
            'variantAttributes': [{'id': as_id(attr['id']), 'options': [opt]}],
            'inventory': {
                'unit': 'unit', 'unitCost': spec['price'], 'initialQuantity': 0,
                'warehouses': [{'id': as_id(warehouse['id']), 'initialQuantity': 0,
                                'minQuantity': 0, 'maxQuantity': 0}],
            },
        } for opt in opt_ids],
    }
    if item_cat:
        body['itemCategory'] = {'id': as_id(item_cat['id'])}
    if ref.get('category'):
        body['category'] = {'id': as_id(ref['category']['id'])}
    acc = {k: as_id(accounting[k]['id']) for k in ('inventory', 'inventariablePurchase') if accounting.get(k)}
    if acc:
        body['accounting'] = acc

    created = api.post('/items', body)
    full = api.get(f"/items/{created['id']}", fields='itemVariants')
    if wrong_costs(full, spec['price']):
        try:
            set_cost(api, created['id'], body, spec['price'])
        except Exception as e:  # el ítem ya existe: avisar y seguir con la revisión
            print(f'    ! No se pudo fijar el costo: {e}')
        full = api.get(f"/items/{created['id']}", fields='itemVariants')
    bad_cost = wrong_costs(full, spec['price'])
    got = sorted(v['name'] for v in full.get('itemVariants', []))
    expected = sorted(f'{name} / {c}' for c in wanted)
    status = 'OK' if got == expected and not bad_cost else 'REVISAR'
    print(f'    -> creado id {created["id"]}: {len(got)} variantes [{status}]')
    if got != expected:
        print(f'       esperado: {expected}\n       quedó:    {got}')
    if bad_cost:
        print(f'       costo distinto de {spec["price"]} en: {bad_cost} (corregirlo en la web de Alegra)')


def main():
    apply = '--aplicar' in sys.argv
    only_store = next((a.split('=', 1)[1].upper() for a in sys.argv if a.startswith('--tienda=')), None)
    only_item = next((a.split('=', 1)[1].upper() for a in sys.argv if a.startswith('--solo=')), None)
    print('MODO:', 'CREAR EN ALEGRA' if apply else 'SIMULACIÓN (no se crea nada; usar --aplicar)')
    for store in STORES:
        if only_store and store != only_store:
            continue
        print(f'\n===== {store} =====')
        api = Alegra(store)
        warehouse = api.default_warehouse()
        print(f'  bodega: {warehouse["name"]} (id {warehouse["id"]})')
        for spec in ITEMS:
            if only_item and spec['name'].upper() != only_item:
                continue
            try:
                plan_item(api, spec, warehouse, apply)
            except Exception as e:  # una prenda con error no frena las demás
                print(f'  ! ERROR en {spec["name"]}: {e}')


if __name__ == '__main__':
    main()
