"""Monta o pacote para postagem MANUAL a partir dos masters em qualidade cheia.

Lê /renders/<clip_id>.mp4 (C:\\ViceScale\\renders), copia para
/downloads/pacote_<data>/NN - <data hora> - <título>.mp4 com um .txt
(título, descrição, programar para) e um roteiro.md com a tabela.

Uso (container celery, que monta /renders e /downloads):
    PYTHONPATH=/app python scripts/build_manual_pack.py plano.json
plano.json: [{"clip_id": "...", "when": "2026-11-14T10:00:00-03:00", "title": "...", "description": "..."}]
"""
import json
import os
import re
import shutil
import sys
from datetime import datetime


def main() -> None:
    plan = json.load(open(sys.argv[1], encoding="utf-8"))
    day = datetime.fromisoformat(plan[0]["when"]).strftime("%Y-%m-%d")
    out = f"/downloads/pacote_{day}"
    os.makedirs(out, exist_ok=True)
    rows = []
    for n, item in enumerate(plan, 1):
        src = f"/renders/{item['clip_id']}.mp4"
        when = datetime.fromisoformat(item["when"])
        safe = re.sub(r'[\\/:*?"<>|]', "", item["title"])[:60].strip()
        base = f"{n:02d} - {when:%d-%m %Hh%M} - {safe}"
        shutil.copyfile(src, os.path.join(out, base + ".mp4"))
        with open(os.path.join(out, base + ".txt"), "w", encoding="utf-8") as f:
            f.write(f"TÍTULO:\n{item['title']}\n\nDESCRIÇÃO:\n{item['description']}\n\n"
                    f"PROGRAMAR PARA: {when:%d/%m/%Y às %H:%M}\n")
        rows.append(f"| {n:02d} | {when:%d/%m %H:%M} | {item.get('kind', '')} | {item['title']} |")
    with open(os.path.join(out, "roteiro.md"), "w", encoding="utf-8") as f:
        f.write("# Pacote para postar\n\n| # | Programar para | Tipo | Título |\n|---|---|---|---|\n")
        f.write("\n".join(rows) + "\n")
    print(out)


if __name__ == "__main__":
    main()
