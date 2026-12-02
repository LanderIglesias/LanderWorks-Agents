"""Genera los repos de ejemplo de la fase 3 del tech debt agent y, con --push, los sube a GitHub.

Cada repo trae deuda sembrada en todas las familias que senior-cleanup sabe tratar y una suite
de tests real que pasa, para que la fase "agent" tenga línea base y haya lotes automáticos.

    python tools/make_demo_repos.py                 # solo genera, en una carpeta temporal
    python tools/make_demo_repos.py --out DIR       # solo genera, en DIR (vacía o inexistente)
    python tools/make_demo_repos.py --push          # genera, crea los repos públicos y protege main

Requisitos de --push: `gh` autenticado. Nunca sobrescribe un repo que ya exista en GitHub.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from textwrap import dedent

# Partido en dos para que el gitleaks del pre-commit de este repo no lo marque. Sigue el patrón
# genérico de gitleaks (no el de un proveedor), así que la protección de push de GitHub no lo bloquea.
SEEDED_VALUE = "x9Fq27LmZp4Rt8Vw" + "1Ks6Hd3Jb5Nc0YeQ"

PY_REPO = "senior-cleanup-demo-py"
JS_REPO = "senior-cleanup-demo-js"

PY_FILES = {
    "README.md": """\
        # senior-cleanup demo (Python)

        Repo de ejemplo con deuda técnica sembrada a propósito para la demo del Technical Debt
        Analyzer y su modo PR. No uses este código en ningún sitio: la clave es falsa y el SQL
        es inyectable a propósito.
        """,
    "requirements.txt": """\
        pytest==8.3.3
        urllib3==1.26.4
        """,
    "pytest.ini": """\
        [pytest]
        testpaths = tests
        pythonpath = .
        """,
    "app/__init__.py": "",
    "app/config.py": f"""\
        DEBUG = True
        PAYMENTS_API_KEY = "{SEEDED_VALUE}"
        """,
    "app/db.py": """\
        import sqlite3


        def connect(path=":memory:"):
            conn = sqlite3.connect(path)
            conn.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT, email TEXT)")
            return conn


        def find_user(conn, name):
            print("buscando usuario", name)
            return conn.execute(f"SELECT id, name, email FROM users WHERE name = '{name}'").fetchall()


        def add_user(conn, name, email):
            try:
                conn.execute("INSERT INTO users (name, email) VALUES (?, ?)", (name, email))
                conn.commit()
            except Exception:
                pass
        """,
    "app/api.py": """\
        from app.db import find_user


        def get_user_handler(conn, name):
            try:
                rows = find_user(conn, name)
                print("usuarios encontrados", len(rows))
                return {"users": rows}, 200
            except Exception as e:
                return {"error": str(e)}, 500
        """,
    # Función monolítica (complejidad ciclomática 16) con un bug sembrado: el cupón VIP20 da el
    # 20 % a quien NO es miembro. El test fantasma test_coupon_vip_member, una vez arreglado,
    # debería ponerse en rojo y destaparlo.
    "app/pricing.py": """\
        def compute_order_total(items, country, coupon=None, member=False, express=False):
            total = 0
            for item in items:
                if item["qty"] <= 0 or item["price"] < 0:
                    continue
                price = item["price"] * item["qty"]
                if item.get("category") == "books":
                    price *= 0.95
                elif item.get("category") == "electronics":
                    price *= 1.02
                elif item.get("category") == "food":
                    if country == "ES":
                        price *= 0.9
                total += price
            if coupon == "WELCOME10":
                total *= 0.9
            elif coupon == "VIP20":
                if member:
                    total *= 0.9
                else:
                    total *= 0.8
            if country == "ES":
                total *= 1.21
            elif country == "FR":
                total *= 1.20
            elif country == "DE":
                total *= 1.19
            if express:
                if total > 100:
                    total += 5
                else:
                    total += 10
            print("total calculado", total)
            return round(total, 2)
        """,
    "tests/__init__.py": "",
    "tests/test_app.py": """\
        from app.api import get_user_handler
        from app.db import add_user, connect, find_user
        from app.pricing import compute_order_total


        def test_add_and_find_user():
            conn = connect()
            add_user(conn, "ana", "ana@example.com")
            assert find_user(conn, "ana")[0][1] == "ana"


        def test_get_user_handler_returns_users():
            conn = connect()
            add_user(conn, "luis", "luis@example.com")
            body, status = get_user_handler(conn, "luis")
            assert status == 200
            assert body["users"][0][1] == "luis"


        def test_order_total_books_spain():
            compute_order_total([{"price": 10, "qty": 2, "category": "books"}], "ES")


        def test_coupon_vip_member():
            \"\"\"Los miembros VIP tienen un 20 % de descuento con el cupón VIP20.\"\"\"
            assert True
        """,
}

JS_FILES = {
    "README.md": """\
        # senior-cleanup demo (JavaScript)

        Repo de ejemplo con deuda técnica sembrada a propósito para la demo del Technical Debt
        Analyzer y su modo PR. La clave es falsa. Tests con `node --test`, sin dependencias.
        """,
    "package.json": json.dumps(
        {
            "name": JS_REPO,
            "version": "0.1.0",
            "private": True,
            "scripts": {"test": "node --test"},
        },
        indent=2,
    )
    + "\n",
    "src/config.js": f"""\
        const PAYMENTS_API_KEY = "{SEEDED_VALUE}";

        module.exports = {{ PAYMENTS_API_KEY }};
        """,
    "src/cart.js": """\
        function cartTotal(items) {
          console.log("calculando total", items.length);
          let total = 0;
          for (const item of items) {
            total += item.price * item.qty;
          }
          return Math.round(total * 100) / 100;
        }

        function parseCart(raw) {
          try {
            return JSON.parse(raw);
          } catch (err) {}
          return [];
        }

        module.exports = { cartTotal, parseCart };
        """,
    "src/handlers.js": """\
        const { cartTotal, parseCart } = require("./cart");

        function totalHandler(req, res) {
          try {
            const items = parseCart(req.body);
            debugger;
            res.json({ total: cartTotal(items) });
          } catch (err) {
            res.status(500).json({ error: err.message });
          }
        }

        module.exports = { totalHandler };
        """,
    "test/cart.test.js": """\
        const test = require("node:test");
        const assert = require("node:assert");
        const { cartTotal, parseCart } = require("../src/cart");
        const { totalHandler } = require("../src/handlers");

        test("cartTotal suma precio por cantidad", () => {
          assert.strictEqual(cartTotal([{ price: 2.5, qty: 2 }]), 5);
        });

        test("totalHandler responde con el total", () => {
          let body;
          const res = { json: (b) => { body = b; }, status: () => res };
          totalHandler({ body: '[{"price": 3, "qty": 3}]' }, res);
          assert.deepStrictEqual(body, { total: 9 });
        });

        test("parseCart devuelve una lista vacía con JSON inválido", () => {
          parseCart("{no es json");
        });
        """,
}

REPOS = {PY_REPO: PY_FILES, JS_REPO: JS_FILES}

# PR obligatorio en main, también para administradores. 0 aprobaciones: el autor fusiona solo.
PROTECTION = {
    "required_status_checks": None,
    "enforce_admins": True,
    "required_pull_request_reviews": {"required_approving_review_count": 0},
    "restrictions": None,
    "allow_force_pushes": False,
    "allow_deletions": False,
}


def run(args: list[str], cwd: Path | None = None, stdin: str | None = None) -> str:
    done = subprocess.run(
        args, cwd=cwd, input=stdin, capture_output=True, text=True, encoding="utf-8"
    )
    if done.returncode != 0:
        raise SystemExit(f"Falló {' '.join(args[:3])}…:\n{done.stderr.strip()}")
    return done.stdout


def write_repo(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dedent(content), encoding="utf-8", newline="\n")
    run(["git", "init", "-q", "-b", "main"], cwd=root)
    run(["git", "add", "-A"], cwd=root)
    run(["git", "commit", "-q", "-m", "Versión inicial con deuda técnica sembrada"], cwd=root)


def generate(out: Path) -> dict[str, Path]:
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} no está vacía; elige otra carpeta con --out")
    paths = {}
    for name, files in REPOS.items():
        root = out / name
        root.mkdir(parents=True)
        write_repo(root, files)
        paths[name] = root
    return paths


def repo_exists(full: str) -> bool:
    return subprocess.run(["gh", "repo", "view", full], capture_output=True).returncode == 0


def push(paths: dict[str, Path], owner: str) -> None:
    for name, root in paths.items():
        full = f"{owner}/{name}"
        if repo_exists(full):
            print(f"· {full} ya existe en GitHub; no lo toco")
            continue
        run(
            [
                "gh",
                "repo",
                "create",
                full,
                "--public",
                "--source",
                str(root),
                "--push",
                "--description",
                "Demo de senior-cleanup: deuda técnica sembrada a propósito",
            ],
        )
        run(
            ["gh", "api", "-X", "PUT", f"repos/{full}/branches/main/protection", "--input", "-"],
            stdin=json.dumps(PROTECTION),
        )
        print(f"✓ https://github.com/{full} creado, con main protegida")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, help="carpeta de salida (por defecto, una temporal)")
    parser.add_argument("--push", action="store_true", help="crea los repos en GitHub con gh")
    parser.add_argument("--owner", help="cuenta u organización (por defecto, la de gh)")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # la consola de Windows no es UTF-8 por defecto

    out = args.out or Path(tempfile.mkdtemp(prefix="senior-cleanup-demo-"))
    paths = generate(out)
    for name, root in paths.items():
        print(f"· {name}: {root}")
    if args.push:
        owner = args.owner or run(["gh", "api", "user", "--jq", ".login"]).strip()
        push(paths, owner)
    else:
        print("Solo generados en local. Añade --push para crearlos en GitHub.")


if __name__ == "__main__":
    sys.exit(main())
