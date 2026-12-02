import subprocess
from pathlib import Path

import pytest

from backend.agents.tech_debt_agent.fix import patches as patches_mod
from backend.agents.tech_debt_agent.fix.patches import (
    PatchRejected,
    apply_patches,
    validate_patches,
)

ID = ["-c", "user.name=t", "-c", "user.email=t@t"]


def git(repo: Path, *args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["git", *ID, *args], cwd=repo, input=stdin, capture_output=True, text=True, check=True
    ).stdout.strip()


@pytest.fixture
def pristine(tmp_path):
    repo = tmp_path / "pristine"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "init")
    return repo


@pytest.fixture
def make_patch(pristine, tmp_path):
    counter = iter(range(1000))

    def make(change, add_all: bool = True) -> Path:
        n = next(counter)
        work = tmp_path / f"work{n}"
        git(tmp_path, "clone", "-q", str(pristine), str(work))
        change(work)
        if add_all:  # `add -A` borraría del índice lo que no existe en disco (symlinks, submódulos)
            git(work, "add", "-A")
        git(work, "commit", "-qm", f"cambio {n}")
        out = tmp_path / f"patches{n}"
        git(work, "format-patch", "-q", "-1", "-o", str(out))
        return next(out.iterdir())

    return make


def write(rel: str, content: str | bytes):
    def change(repo: Path):
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content)

    return change


def index_entry(mode: str, rel: str):
    """Symlinks y submódulos por el índice, sin depender de privilegios de Windows."""

    def change(repo: Path):
        sha = (
            git(repo, "hash-object", "-w", "--stdin", stdin="target")
            if mode == "120000"
            else git(repo, "rev-parse", "HEAD")
        )
        git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{sha},{rel}")

    return change


def raw_patch(tmp_path: Path, rel: str) -> Path:
    """Parche escrito a mano para rutas que git se niega a commitear."""
    p = tmp_path / f"raw{abs(hash(rel))}.patch"
    p.write_text(
        f"diff --git a/{rel} b/{rel}\nnew file mode 100644\n--- /dev/null\n+++ b/{rel}\n"
        "@@ -0,0 +1 @@\n+x = 1\n"
    )
    return p


def test_parche_valido_se_aplica(pristine, make_patch):
    p = make_patch(write("a.py", "x = 2\n"))
    validate_patches(pristine, [p])
    shas = apply_patches(pristine, [p], "senior-cleanup/abc1234")
    assert len(shas) == 1
    assert git(pristine, "branch", "--show-current") == "senior-cleanup/abc1234"
    assert git(pristine, "rev-parse", "HEAD") == shas[0]
    assert (pristine / "a.py").read_text() == "x = 2\n"


def test_parches_encadenados_se_validan_y_aplican(pristine, make_patch, tmp_path):
    work = tmp_path / "chain"
    git(tmp_path, "clone", "-q", str(pristine), str(work))
    for i in (2, 3):
        (work / "a.py").write_text(f"x = {i}\n")
        git(work, "commit", "-qam", f"lote {i}")
    out = tmp_path / "chain_out"
    git(work, "format-patch", "-q", "-2", "-o", str(out))
    ps = sorted(out.iterdir())
    validate_patches(pristine, ps)
    assert len(apply_patches(pristine, ps, "b")) == 2


@pytest.mark.parametrize(
    "rel", [".github/workflows/x.yml", "sub/.gitattributes", ".gitattributes", "lib/.gitmodules"]
)
def test_rutas_prohibidas_commit_real(pristine, make_patch, rel):
    with pytest.raises(PatchRejected, match="prohibid"):
        validate_patches(pristine, [make_patch(write(rel, "x\n"))])


@pytest.mark.parametrize(
    "rel",
    [
        ".GITHUB/x",
        ".Git/hooks/x",
        "sub/.git/config",
        ".git./config",
        "GIT~1/config",
        ".gitmodules",
        "../evil.py",
        "a/../../evil.py",
        "/etc/evil",
        "..\\evil.py",
        "C:/evil.py",
    ],
)
def test_rutas_prohibidas_o_que_escapan(pristine, tmp_path, rel):
    with pytest.raises(PatchRejected, match="ruta"):
        validate_patches(pristine, [raw_patch(tmp_path, rel)])


def test_symlink_rechazado(pristine, make_patch):
    with pytest.raises(PatchRejected):
        validate_patches(pristine, [make_patch(index_entry("120000", "link"), add_all=False)])


def test_submodulo_rechazado(pristine, make_patch):
    with pytest.raises(PatchRejected):
        validate_patches(pristine, [make_patch(index_entry("160000", "sub"), add_all=False)])


def test_binario_rechazado(pristine, make_patch):
    with pytest.raises(PatchRejected, match="binario"):
        validate_patches(pristine, [make_patch(write("img.bin", b"\x00\x01\x02" * 50))])


def test_cambio_de_modo_rechazado(pristine, make_patch):
    def change(r):
        # También en disco: en Linux (core.fileMode=true) `add -A` releería el modo 644.
        (r / "a.py").chmod(0o755)
        git(r, "update-index", "--chmod=+x", "a.py")

    p = make_patch(change)
    with pytest.raises(PatchRejected):
        validate_patches(pristine, [p])


def test_ejecutable_nuevo_rechazado(pristine, make_patch):
    def change(r):
        write("run.sh", "echo hi\n")(r)
        (r / "run.sh").chmod(0o755)  # en disco, por lo mismo que el test anterior
        git(r, "add", "run.sh")
        git(r, "update-index", "--chmod=+x", "run.sh")

    with pytest.raises(PatchRejected):
        validate_patches(pristine, [make_patch(change)])


def test_demasiados_archivos(pristine, make_patch):
    def change(r):
        for i in range(201):
            (r / f"f{i}.py").write_text("x = 1\n")

    with pytest.raises(PatchRejected, match="archivos"):
        validate_patches(pristine, [make_patch(change)])


def test_demasiado_grande(pristine, tmp_path):
    p = tmp_path / "big.patch"
    p.write_bytes(b"x" * (patches_mod.MAX_PATCH_BYTES + 1))
    with pytest.raises(PatchRejected, match="grande"):
        validate_patches(pristine, [p])


def test_parche_ilegible_rechazado(pristine, tmp_path):
    p = tmp_path / "basura.patch"
    p.write_text("diff --git a/x\n@@ roto")
    with pytest.raises(PatchRejected):
        validate_patches(pristine, [p])


def test_hook_plantado_no_se_ejecuta(pristine, make_patch, tmp_path):
    pwned = tmp_path / "PWNED"
    hook = f'#!/bin/sh\ntouch "{pwned.as_posix()}"\n'
    hooks = pristine / ".git" / "hooks"
    for name in ("applypatch-msg", "pre-applypatch", "post-applypatch", "post-checkout"):
        (hooks / name).write_text(hook, newline="\n")
        (hooks / name).chmod(0o755)
    # Control: sin la protección, el hook sí se ejecuta en esta máquina.
    git(pristine, "checkout", "-q", "-b", "control")
    git(pristine, "checkout", "-q", "main")
    assert pwned.exists(), "el hook de control no se ejecutó: el test no probaría nada"
    pwned.unlink()

    p = make_patch(write("a.py", "x = 3\n"))
    apply_patches(pristine, [p], "b")
    assert not pwned.exists()


def test_aplica_con_autocrlf_true(pristine, make_patch):
    git(pristine, "config", "core.autocrlf", "true")
    p = make_patch(write("a.py", "x = 4\n"))
    assert len(apply_patches(pristine, [p], "b")) == 1


def test_fallo_al_aplicar_deja_el_repo_limpio(pristine, make_patch):
    p = make_patch(write("a.py", "x = 5\n"))
    (pristine / "a.py").write_text("otra cosa\n")
    git(pristine, "commit", "-qam", "diverge")
    with pytest.raises(PatchRejected):
        apply_patches(pristine, [p], "b")
    assert not (pristine / ".git" / "rebase-apply").exists()


@pytest.mark.parametrize("rel", ["data/120000.csv", "docs/mode change notes.md", "160000.txt"])
def test_nombre_con_modo_no_se_confunde(pristine, make_patch, rel):
    # El resumen dice "create mode 100644 data/120000.csv": solo cuenta el campo de modo.
    validate_patches(pristine, [make_patch(write(rel, "x\n"))])


@pytest.mark.parametrize("mode", ["120000", "160000"])
def test_cambio_de_symlink_o_submodulo_existente_rechazado(pristine, make_patch, mode):
    # Modificar uno que ya existe no deja línea de modo en --summary: se mira el modo en HEAD.
    index_entry(mode, "link")(pristine)
    git(pristine, "commit", "-qm", "link")

    def retarget(repo: Path):
        sha = (
            git(repo, "hash-object", "-w", "--stdin", stdin="/etc/passwd")
            if mode == "120000"
            else git(repo, "rev-parse", "HEAD")
        )
        git(repo, "update-index", "--cacheinfo", f"{mode},{sha},link")

    with pytest.raises(PatchRejected, match="symlink o submódulo"):
        validate_patches(pristine, [make_patch(retarget, add_all=False)])
