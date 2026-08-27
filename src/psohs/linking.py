"""Cross-repository study grouping.

The same study is routinely mirrored: a GEO series becomes ``E-GEOD-*`` in
ArrayExpress, is re-processed into the Single Cell Expression Atlas, is registered as
a BioProject with an SRA study, and may be re-hosted by HCA, SCP, or Zenodo. Counting
those as five datasets would inflate the database and mislead any downstream analysis.

Grouping is by transitive closure over accession evidence. Titles are used only in one
narrow case, described at :func:`_title_key`.
"""

from __future__ import annotations

import re

GSE_RX = re.compile(r"\bGSE\d{3,7}\b", re.I)
EGEOD_RX = re.compile(r"\bE-GEOD-(\d{3,7})\b", re.I)
SRP_RX = re.compile(r"\b(?:SRP|ERP|DRP)\d{6,}\b", re.I)
PRJ_RX = re.compile(r"\bPRJ[NED][AB]\d+\b", re.I)
EMTAB_RX = re.compile(r"\bE-(?:MTAB|ANND|CURD|HCAD|PROT)-\d+\b", re.I)
PHS_RX = re.compile(r"\bphs\d{6}\b", re.I)

# Repository preference when electing the primary record of a group: repositories
# that hold raw data and canonical metadata outrank mirrors and re-analyses.
PRIMARY_RANK = [
    "GEO", "ArrayExpress", "Human Cell Atlas", "Single Cell Portal",
    "Single Cell Expression Atlas", "EGA", "dbGaP", "SRA", "BioProject",
    "BioStudies", "ImmPort", "Synapse", "Zenodo", "Figshare",
]

# Repositories where one study is routinely deposited as many sibling records — one
# per sample, per figure, or per processed object — all carrying the same title.
# Restricted to general-purpose repositories, which have no accession that ties the
# siblings together.
TITLE_GROUPING_REPOS = {"Zenodo", "Figshare"}
_PUNCT_RX = re.compile(r"[^a-z0-9]+")

# Enumerators that distinguish sibling depositions of one study. Two shapes occur:
# spelled-out ("part 2", "sample 3") and a trailing parenthesised subject code
# ("(P2)", "(N3)", "(HC-1)") -- the form Zenodo depositors actually use.
_PART_RX = re.compile(
    r"\b(?:part|sample|batch|donor|patient|subject|replicate|rep|file|volume|set)\s*[_\-#]?\s*\d+\b"
    r"|\b\d+\s*of\s*\d+\b",
    re.I,
)
# Trailing "(P2)" / "(HC-12)". Deliberately narrow: at most 3 leading letters and at
# most 3 digits, anchored at the end of the title, and never an accession prefix --
# "(GSE12345)" or "(PRJNA...)" identify the study and must not be stripped.
_TRAILING_CODE_RX = re.compile(
    r"\s*\((?!(?:GSE|GSM|GDS|SRR|SRP|SRX|PRJ|PMC|EGA|MTAB)\b)"
    r"[A-Za-z]{0,3}[-_ ]?\d{1,3}[A-Za-z]?\s*\)\s*$",
    re.I,
)


def _title_key(rec) -> str | None:
    """Grouping key for sibling depositions of one study, or ``None``.

    **Titles are never used across repositories.** A study and an independent
    re-analysis of it often share a near-identical title while being genuinely
    different database entries, so accessions are the only cross-repository evidence.

    Within a *single* general-purpose repository the risk inverts. Zenodo assigns a
    separate record (and DOI) to every file in a deposition, so one study appears as
    a run of records with byte-identical titles and sequential ids -- e.g. eight
    copies of "Single-cell transcriptome of skin biopsy-derived cells from healthy
    controls and psoriasis patients". Treating those as eight studies is simply wrong,
    and an independent re-analysis deposited in the same repository would carry its
    own title. Trailing enumerators -- "part 2", "(P2)", "(N3)" -- are stripped so
    siblings that *are* numbered still collapse.
    """
    if rec.repository not in TITLE_GROUPING_REPOS:
        return None
    title = (rec.title or "").strip()
    title = _TRAILING_CODE_RX.sub("", title).lower()
    title = _PART_RX.sub(" ", title)
    key = _PUNCT_RX.sub("-", title).strip("-")
    # Short titles ("table 1", "data") are too generic to be identifying.
    return f"TITLE:{rec.repository}:{key}" if len(key) >= 25 else None



def _tokens(rec) -> set[str]:
    """Accession tokens that identify the *underlying study*, normalized."""
    blob = " ".join([
        rec.accession or "", rec.secondary_accessions or "", rec.notes or "",
        rec.title or "", rec.summary[:1500] if rec.summary else "",
    ])
    toks: set[str] = set()
    for m in GSE_RX.findall(blob):
        toks.add(m.upper())
    for num in EGEOD_RX.findall(blob):
        toks.add(f"GSE{num}")  # E-GEOD-12345 is the ArrayExpress mirror of GSE12345
    for rx in (SRP_RX, PRJ_RX, EMTAB_RX, PHS_RX):
        for m in rx.findall(blob):
            toks.add(m.upper())
    return toks


class _Union:
    def __init__(self):
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        self.parent.setdefault(x, x)
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def group_records(records: list, extra_links: list[tuple[str, str, str, str]] | None = None):
    """Assign ``study_group`` / ``is_group_primary`` in place. Returns group count."""
    uf = _Union()
    for rec in records:
        uf.find(rec.record_id)
        for tok in _tokens(rec):
            uf.union(rec.record_id, f"ACC:{tok}")
        tkey = _title_key(rec)
        if tkey:
            uf.union(rec.record_id, tkey)
    for rid, _repo, acc, _rel in extra_links or []:
        if acc:
            uf.union(rid, f"ACC:{acc.upper()}")

    groups: dict[str, list] = {}
    for rec in records:
        groups.setdefault(uf.find(rec.record_id), []).append(rec)

    rank = {r: i for i, r in enumerate(PRIMARY_RANK)}
    for i, (_root, members) in enumerate(sorted(groups.items(), key=lambda kv: kv[0]), start=1):
        # Stable, human-readable group id derived from the elected primary.
        members.sort(key=lambda r: (rank.get(r.repository, 99), -r.confidence, r.record_id))
        primary = members[0]
        gid = f"SG{i:05d}_{primary.repository.replace(' ', '')}_{primary.accession}"[:80]
        for rec in members:
            rec.study_group = gid
            rec.is_group_primary = int(rec.record_id == primary.record_id)
            if len(members) > 1:
                others = [m.record_id for m in members if m.record_id != rec.record_id]
                rec.secondary_accessions = "; ".join(
                    filter(None, [rec.secondary_accessions, "mirrors: " + ", ".join(others)])
                )
    return len(groups)
