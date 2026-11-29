"""Le strade di `_iter_bundle_zip` che nessuna prova guardava: i tre testi a pezzi.

I log MCP, l'inventario e il manifest del bundle entrano come documenti a pezzi. Tre cose
erano scritte solo nel codice: l'etichetta di un log porta il nome del server (o `mcp` se il
percorso è corto), log e inventario hanno pezzi larghi (4000) e il manifest quelli normali
(1500), e ciascuno ha la sua etichetta. Una prova per ciascuna.
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import archive_indexer as ai  # noqa: E402

# quaranta paragrafi da ~300 caratteri: 12.000 in tutto, cioè 3 pezzi da 4000 e 8 da 1500
LUNGO = ("riga di prova lunga quanto basta\n" * 9 + "\n") * 40


def _righe(tmp_path: Path, membri: dict[str, str]) -> list:
    zp = tmp_path / "bundle.zip"
    with zipfile.ZipFile(zp, "w") as z:
        for nome, testo in membri.items():
            z.writestr(nome, testo)
    return list(ai._iter_bundle_zip(zp, ai._Budget()))


def _etichette(righe: list) -> list[str]:
    return [r[1] for r in righe if isinstance(r, tuple)]


def test_un_log_mcp_porta_il_nome_del_server(tmp_path):
    righe = _righe(tmp_path, {"mcp-logs/progetto/server-uno/log.txt": "una riga"})
    assert _etichette(righe) == ["mcp-log:server-uno"]


def test_un_log_mcp_col_percorso_corto_si_chiama_mcp(tmp_path):
    righe = _righe(tmp_path, {"mcp-logs/log.txt": "una riga"})
    assert _etichette(righe) == ["mcp-log:mcp"]


def test_log_e_inventario_hanno_pezzi_larghi_il_manifest_no(tmp_path):
    quanti = {}
    for nome, etichetta in (("mcp-logs/p/s/log.txt", "mcp-log:s"),
                            ("inventario/inventario-sessioni.tsv", "inventario"),
                            ("MANIFEST.md", "manifest")):
        visti = _etichette(_righe(tmp_path, {nome: LUNGO}))
        assert set(visti) == {etichetta}, visti
        quanti[etichetta] = len(visti)
    assert quanti["mcp-log:s"] == quanti["inventario"] < quanti["manifest"], quanti


def test_un_membro_che_nessuno_conosce_lascia_la_sua_lapide(tmp_path):
    righe = _righe(tmp_path, {"cartella-nuova/x.txt": "testo"})
    assert [(r.source, r.reason, r.detail) for r in righe] == [("bundle", "membro-sconosciuto", "cartella-nuova/x.txt")]
