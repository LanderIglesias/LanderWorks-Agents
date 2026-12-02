"""pr_body.py — descripción del PR a partir del informe, plan.json, progress.json y las propuestas.

Las notas y propuestas salen del contenedor, donde el código del repo influye en el agente:
nunca se pegan como Markdown vivo (una @mención notifica, el HTML se interpreta).
"""

from __future__ import annotations

import html
import re

REVIEW_NOTICE = "> Los tests en verde no garantizan que el código sea seguro. La revisión humana es el control final."
MAX_BODY = 60_000
TRUNCATED = "_(Descripción truncada: el resto de propuestas está en el resumen de la demo.)_"
_NOTE_MAX = 300
_ZWSP = chr(0x200B)  # tras "@" rompe la mención sin cambiar el texto visible
_COMMIT_RE = re.compile(r"^fix\(senior-cleanup\): lote (\d+) ·")


def _safe(text: object) -> str:
    """Texto plano para Markdown o HTML: sin etiquetas y sin @menciones."""
    return html.escape(str(text)).replace("@", "@" + _ZWSP)


def _code(text: object) -> str:
    """Código en línea: ni Markdown ni menciones."""
    flat = " ".join(str(text).split()).replace("`", "'")[:_NOTE_MAX]
    return f"`{flat}`"


def _fenced(text: str) -> str:
    """La propuesta entera en un bloque diff: las líneas +/- se colorean y nada se interpreta."""
    lines = [ln for ln in text.strip("\n").splitlines() if not ln.lstrip().startswith("```")]
    return "```diff\n" + "\n".join(lines) + "\n```"


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def batch_commits(log: list[tuple[str, str]]) -> dict[int, str]:
    """De (sha_corto, asunto) a {lote: sha} para los commits de la skill."""
    out = {}
    for sha, subject in log:
        if m := _COMMIT_RE.match(subject):
            out[int(m.group(1))] = sha
    return out


def build_pr_body(
    report: dict, plan: dict, progress: dict, proposals: dict[int, str], commits: dict[int, str]
) -> str:
    names = {f.get("id"): f.get("name") for f in report.get("families", [])}
    states = progress.get("batches", {})
    applied, reverted, bugs, confirm, other = [], [], [], [], []
    for b in plan.get("batches", []):
        st = states.get(str(b["id"]), {})
        status, note = st.get("status", "pending"), st.get("note", "")
        fam = _safe(names.get(b["family"], f"familia {b['family']}"))
        line = f"- Lote {b['id']} · {fam} · {_n(len(b['findings']), 'hallazgo')}"
        if status in ("applied", "kept_red"):
            # Parcial: "parcial: … · test rojo: <id> · <motivo>"; lo descartado es un posible bug.
            # ponytail: un hallazgo descartado por cada "test rojo:" de la nota.
            note, sep, red = note.partition("test rojo:")
            note = note.rstrip(" ·")
            # La nota es texto libre del agente: nunca un recuento negativo.
            fixed = max(0, len(b["findings"]) - (red.count("test rojo:") + 1 if sep else 0))
            line = f"- Lote {b['id']} · {fam} · {_n(fixed, 'hallazgo')}"
            sha = commits.get(b["id"])
            tail = (f" · {sha}" if sha else "") + (f" · {_code(note)}" if note else "")
            applied.append((fixed, b, line + tail))
            if sep:
                bugs.append(f"- Lote {b['id']} · {fam} · {_code(sep + red)}")
        elif status == "reverted":
            reverted.append(line + (f" · {_code(note)}" if note else ""))
        elif status == "skipped" and note.startswith("test rojo"):
            bugs.append(f"{line} · {_code(note)}")
        elif status == "skipped" and b["mode"] == "confirm":
            confirm.append((b, note))
        else:
            other.append(f"{line} · {_safe(status)}")

    found = sum(fixed for fixed, _, _ in applied)
    k = sum(1 for _, b, _ in applied if b["id"] in commits)
    head = [
        f"## senior-cleanup · {_safe(report.get('repo', ''))} @ {str(report.get('head_sha', ''))[:7]}",
        "",
        REVIEW_NOTICE,
        "",
        f"{_n(found, 'hallazgo')} arreglado{'' if found == 1 else 's'} en {_n(k, 'commit')} "
        f"(puntuación del informe: {report.get('score', '?')}/100). "
        "Generado por senior-cleanup en modo headless. Nada de este PR se ha fusionado.",
    ]

    outside = [*other]
    outside += [
        f"- Secreto solo en el historial: {_code(h.get('file', ''))} ({_code(h.get('rule', ''))}). "
        "Sigue expuesto: rota la credencial en el proveedor."
        for h in plan.get("history_only", [])
    ]
    outside += [
        f"- Descartado: {_code(r.get('file', ''))} · {_code(r.get('title', ''))} ({_safe(r.get('reason', ''))})"
        for r in plan.get("rejected", [])
    ]
    outside += [
        f"- No analizado: {_safe(n.get('name', ''))} ({_safe(n.get('reason', ''))})"
        for n in plan.get("not_analyzed", [])
    ]

    # "Fuera de este PR" va antes de las propuestas: el aviso de rotar no se trunca.
    sections = [
        ("Aplicado (lotes automáticos, tests verdes)", [line for _, _, line in applied]),
        ("Revertidos (rompían tests)", reverted),
        ("Posibles bugs destapados (test rojo descartado)", bugs),
        ("Fuera de este PR", outside),
    ]
    parts = ["\n".join(head)]
    parts += [f"### {title}\n" + "\n".join(items) for title, items in sections if items]
    fixed = "\n\n".join(parts)

    budget = MAX_BODY - len(TRUNCATED) - 2
    if len(fixed) > budget:
        return fixed[:budget].rsplit("\n", 1)[0] + "\n\n" + TRUNCATED

    out, omitted = fixed, 0
    if confirm:
        out += "\n\n### Propuestas que requieren revisión humana\n"
        for i, (b, note) in enumerate(confirm, 1):
            f = b["findings"][0]
            more = f" (+{len(b['findings']) - 1})" if len(b["findings"]) > 1 else ""
            summary = _safe(
                f"[{i}/{len(confirm)}] {f.get('severity')} · {f.get('title')} · "
                f"{f.get('file')}:{f.get('line_start')}{more}"
            )
            text = proposals.get(b["id"]) or note or "(sin propuesta)"
            block = f"\n<details><summary>{summary}</summary>\n\n{_fenced(text)}\n\n</details>\n"
            if len(out) + len(block) > budget:
                omitted += 1  # se omite entera: cortarla dejaría un bloque abierto
                continue
            out += block
    return out + (f"\n\n{TRUNCATED}" if omitted else "")
