from dataclasses import dataclass
from functools import cache
from urllib.parse import quote, unquote

DOC_TYPES_PARAM = "type"


@dataclass(frozen=True)
class DocTypeGroup:
    display: str
    doc_types: dict[str, str]  # code du type de document -> libellé
    code: str | None = None  # code du chapitre ; None pour un groupe sans chapitre (« Divers »)


# Référentiel unique des types de documents (chapitres et types rattachés), servi au front par GET /cohort/doc-types/.
# L'ordre des groupes et des types est l'ordre d'affichage dans le front.
DOC_TYPE_GROUPS: tuple[DocTypeGroup, ...] = (
    DocTypeGroup(
        code="CR-AUTRE",
        display="Comptes Rendus Autres",
        doc_types={
            "CR-BILFONC": "CR Bilan fonctionnel",
            "CR-DIALY": "CR Dialyse",
            "CR-ANESTH": "CR Anesthésie",
            "CR-STAFF": "CR Staff médical",
            "CR-NUTRI": "CR Nutrition / diététique",
            "CR-ACTE-THER": "CR Acte thérapeutique",
            "CR-SAMU": "CR Intervention SAMU",
            "CR-RCP": "CR Réunion de concertation pluridisciplinaire (RCP)",
            "CR-OP": "CR Opératoire",
            "CR-BPOSTOPER": "CR Bilan post-opératoire",
            "CR-ACCOU": "CR Accouchement",
            "CR-HAD": "CR Hospitalisation à domicile (HAD)",
            "CR-BPREOPER": "CR Bilan pré-opératoire",
            "CR-URG": "CR Urgence",
            "CR-ANAPATH": "CR Anatomopathologie",
        },
    ),
    DocTypeGroup(
        code="CR-CONS",
        display="Comptes Rendus Consultation",
        doc_types={
            "CR-CONS-ANESTH": "CR Consultation d’anesthésie",
            "CR-CONS-OPH": "CR Consultation d’ophtalmologie",
            "CR-TELECONS": "CR Téléconsultation",
        },
    ),
    DocTypeGroup(
        code="CR-EXAM",
        display="Comptes Rendus Examens",
        doc_types={
            "CR-ENDO-DIG": "CR Endoscopie digestive",
            "CR-DOP-MI": "CR Doppler membres inférieurs",
            "CR-ECHO-OBS": "CR Échographie obstétricale",
            "CR-ECG": "CR Électrocardiogramme (ECG)",
            "CR-RECTO": "CR Rectoscopie",
            "CR-BRONC": "CR Bronchoscopie",
            "CR-EEG": "CR Électroencéphalogramme (EEG)",
            "CR-ACTES-DG": "CR Actes diagnostiques",
            "CR-BIOLO": "CR Biologie",
            "CR-CORO": "CR Coronarographie",
            "CR-ECHO-COEUR": "CR Échographie cardiaque",
            "CR-BUD": "CR Bilan urodynamique (BUD)",
            "CR-IMAG": "CR Imagerie médicale",
            "CR-ANUSC": "CR Anuscopie",
            "CR-EFR": "CR Explorations fonctionnelles respiratoires (EFR)",
            "CR-COLO": "CR Coloscopie",
        },
    ),
    DocTypeGroup(
        code="CRH",
        display="Comptes Rendus Hospitalisation",
        doc_types={
            "CRH-GHR": "CR Hospitalisation GHR",
            "CRH-CHIR": "CR Hospitalisation chirurgie",
            "CRH-HDJ": "CR Hospitalisation de jour (HDJ)",
            "CRH-HDS": "CR Hospitalisation de semaine (HDS)",
            "CRH-SDC": "CR Séjour de courte durée (SDC)",
            "CRH-HC": "CR Hospitalisation complète",
        },
    ),
    DocTypeGroup(
        display="Divers",  # pas de chapitre : ces types n'entraînent pas d'ajout de parent
        doc_types={
            "MULTI": "Document multi-pages",
            "Pending classification": "En attente de classification",
            "INCONNU": "inconnu",
            "DOC-SCAN": "Document scanné",
            "DOC-IMPOR": "Document importé",
        },
    ),
    DocTypeGroup(
        code="LT",
        display="Lettres",
        doc_types={
            "SYNTH": "Lettre de synthèse",
            "DOC-EVOL": "Document Evolution clinique",
            "LT-SOR": "Lettre de sortie",
            "DOC-PAT": "Document remis au patient",
            "LT-AUTR": "Autre lettre",
            "LT-TRANSF": "Lettre de transfert",
            "CERTIF": "Certificat",
            "BMI": "Bilan Médical Initial",
            "QUEST": "Questionnaire",
            "PPS": "Plan personnalisé de soins (PPS)",
        },
    ),
    DocTypeGroup(
        code="ORDO",
        display="Ordonnances",
        doc_types={
            "ORDO-SOIN": "Ordonnance de soins",
            "ORDO-MED": "Ordonnance de médicaments",
            "ORDO-EXAM": "Ordonnance d’examens",
        },
    ),
)


@cache
def get_doc_types() -> dict:
    """Référentiel au format servi au front : {chapters: [{code, display}], docTypes: [{type, code, label}]}"""
    return {
        "chapters": [{"code": group.code, "display": group.display} for group in DOC_TYPE_GROUPS if group.code],
        "docTypes": [{"type": group.display, "code": code, "label": label} for group in DOC_TYPE_GROUPS for code, label in group.doc_types.items()],
    }


@cache
def get_doc_type_to_chapter() -> dict[str, str]:
    """Type de document (enfant) -> code du chapitre (parent). Les types sans chapitre (« Divers ») sont ignorés."""
    return {code: group.code for group in DOC_TYPE_GROUPS if group.code for code in group.doc_types}


def add_parent_doc_types(f_filter: str) -> str:
    """
    Ajoute au paramètre `type=` d'un filtre FHIR DocumentReference le chapitre parent de chaque type sélectionné,
    comme le fait le front pour l'exploration : les documents codés directement sur le chapitre sont ainsi
    aussi retenus à l'export.
    Les autres paramètres (dont `type:not`) sont laissés intacts.
    """
    if not f_filter:
        return f_filter
    doc_type_to_chapter = get_doc_type_to_chapter()
    params = f_filter.split("&")
    for i, param in enumerate(params):
        key, sep, value = param.partition("=")
        if key != DOC_TYPES_PARAM or not sep or not value:
            continue
        codes = unquote(value).split(",")
        missing_parents = []
        for code in codes:
            parent = doc_type_to_chapter.get(code)
            if parent and parent not in codes and parent not in missing_parents:
                missing_parents.append(parent)
        if missing_parents:
            params[i] = f"{key}={quote(','.join(codes + missing_parents), safe='')}"
    return "&".join(params)
