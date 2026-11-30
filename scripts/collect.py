#!/usr/bin/env python3
"""Collecte les données du panneau et les imprime en JSON.

Sessions de l'app Claude (macOS), PR ouvertes d'un dépôt GitHub (via `gh`),
ports locaux à l'écoute, disque. Tout ce qui est propre à une personne (dépôt,
adresse de santé, fuseau, piles locales) vient du fichier de réglages.

N'imprime que des champs choisis (titres, états, numéros) : jamais le
contenu brut des fichiers de session, qui contiennent de la configuration.

Usage : collect.py <config.json> <cli_session_id> [--prs] [--sante]
"""
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

try:
    from zoneinfo import ZoneInfo
except Exception:  # pas de base de fuseaux : heure locale de la machine
    ZoneInfo = None

# Le fuseau des dates affichées : celui de la machine, ou le réglage « fuseau ».
FUSEAU = None


def regler_fuseau(nom):
    """Fixe le fuseau des dates (« Europe/Paris »…) ; vide ou inconnu : celui de la machine."""
    global FUSEAU
    FUSEAU = None
    if nom and ZoneInfo:
        try:
            FUSEAU = ZoneInfo(str(nom))
        except Exception:
            FUSEAU = None

HOME = os.path.expanduser("~")
SESSIONS = os.path.join(HOME, "Library/Application Support/Claude/claude-code-sessions")
LAUNCH = os.path.join(HOME, ".claude/launch.json")
ENV = dict(os.environ, PATH=f"{HOME}/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin")


def run(argv, timeout=20, cwd=None):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=ENV, cwd=cwd)
        return p.returncode, p.stdout
    except Exception:
        return 1, ""


def date_courte(ms):
    """Horodatage (ms) -> « jj/mm HH:MM », dans le fuseau réglé ou celui de la machine."""
    if not ms:
        return ""
    try:
        d = datetime.fromtimestamp(ms / 1000, FUSEAU) if FUSEAU else datetime.fromtimestamp(ms / 1000)
        return d.strftime("%d/%m %H:%M")
    except Exception:
        return ""


def iso_ms(txt):
    """Date ISO de GitHub -> horodatage en ms (0 si illisible)."""
    try:
        return int(datetime.fromisoformat(txt.replace("Z", "+00:00")).astimezone(timezone.utc).timestamp() * 1000)
    except Exception:
        return 0


def masque(t):
    # Pas de code, jeton ou clé dans le panneau.
    t = re.sub(r"\b\d{6,}\b", "••••", t)
    return re.sub(r"[A-Za-z0-9_\-]{32,}", "••••", t)


JOUR = 86400000
LIVREES = ("MERGED", "CLOSED")


def est_ancien(ms, now, jours):
    """Vrai si rien n'a bougé depuis plus de `jours` jours."""
    return bool(ms) and now - ms > jours * JOUR


def dernier_echange(chemin, octets=262144):
    """La dernière entrée « user » ou « assistant » d'une transcription (.jsonl), lue depuis la fin du fichier."""
    try:
        with open(chemin, "rb") as f:
            f.seek(0, 2)
            taille = f.tell()
            f.seek(max(0, taille - octets))
            lignes = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        return None
    for ligne in reversed(lignes):
        if '"user"' not in ligne and '"assistant"' not in ligne:
            continue
        try:
            x = json.loads(ligne)
        except Exception:
            continue
        if x.get("type") in ("user", "assistant"):
            return x
    return None


def taches_de_fond(chemin, now):
    """Le nombre de tâches de fond (sous-agent ou commande lancés « en arrière-plan ») encore en cours :
    lancées, acceptées, sans la notification de fin. Au-delà de 12 h, on n'y croit plus."""
    lancees, finies, refusees = {}, set(), set()
    try:
        with open(chemin, "rb") as f:
            for brut in f:
                if b"run_in_background" not in brut and b"task-notification" not in brut and b"is_error" not in brut:
                    continue
                # La notification de fin peut arriver sous plusieurs formes (message, file d'attente, pièce
                # jointe) : son identifiant suffit, où qu'il soit.
                if b"task-notification" in brut:
                    finies.update(m.decode() for m in re.findall(rb"<tool-use-id>([^<\\]+)</tool-use-id>", brut))
                try:
                    x = json.loads(brut)
                except Exception:
                    continue
                c = (x.get("message") or {}).get("content")
                if x.get("type") == "assistant" and isinstance(c, list):
                    for b in c:
                        entree = b.get("input") or {} if isinstance(b, dict) else {}
                        if isinstance(b, dict) and b.get("type") == "tool_use" and str(entree.get("run_in_background")).lower() == "true":
                            lancees[b.get("id")] = iso_ms(x.get("timestamp") or "")
                elif x.get("type") == "user":
                    blocs = c if isinstance(c, list) else [{"type": "text", "text": c or ""}]
                    for b in blocs:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "tool_result" and b.get("is_error"):
                            refusees.add(b.get("tool_use_id"))
    except Exception:
        return 0
    return sum(1 for i, quand in lancees.items()
               if i not in finies and i not in refusees and quand and now - quand < 12 * 3600 * 1000)


def tour_en_cours(d, now, transcriptions=None, fond=True):
    """Pourquoi la session est au milieu d'un tour, ou "" si elle ne l'est pas : sa transcription finit sur
    un appel d'outil sans réponse, ou sur un message auquel Claude n'a pas encore répondu, et a bougé il y a
    moins de 30 min ; ou des tâches de fond tournent encore (`fond=False` : sans compter celles-ci, pour
    savoir si son tour à elle est fini).
    (Un long outil ne bouge pas le reste du fichier de la session : seul ce signe le voit.)"""
    cli = d.get("cliSessionId")
    if not cli:
        return ""
    chemins = transcriptions(cli) if transcriptions else glob.glob(os.path.join(HOME, ".claude", "projects", "*", f"{cli}.jsonl"))
    for chemin in chemins:
        try:
            if now - os.path.getmtime(chemin) * 1000 > 12 * 3600 * 1000:
                continue
            recent = now - os.path.getmtime(chemin) * 1000 < 30 * 60 * 1000
        except Exception:
            continue
        # Des sous-agents ou des commandes de fond tournent encore : la session travaille,
        # même si son tour à elle est fini.
        # Un sous-agent écrit encore sa propre transcription (relancé après avoir rendu, par exemple).
        actifs = 0
        for f in (glob.glob(os.path.join(chemin[:-len(".jsonl")], "subagents", "agent-*.jsonl")) if fond else []):
            try:
                if now - os.path.getmtime(f) * 1000 < 3 * 60 * 1000:
                    actifs += 1
            except Exception:
                pass
        if actifs:
            return f"{actifs} sous-agent{'s' if actifs > 1 else ''} au travail en ce moment"
        n = taches_de_fond(chemin, now) if fond else 0
        if n > 0:
            return f"{n} tâche{'s' if n > 1 else ''} de fond en cours (sous-agent ou commande)"
        x = dernier_echange(chemin)
        if not x:
            continue
        if not recent:
            continue
        m = x.get("message") or {}
        if x.get("type") == "assistant":
            if m.get("stop_reason") in ("tool_use", None):
                return "un outil tourne, sa réponse n'est pas encore arrivée"
        else:
            c = m.get("content")
            texte = c if isinstance(c, str) else " ".join(str(b.get("text", "")) for b in (c or []) if isinstance(b, dict))
            if "Request interrupted" not in texte:
                return "Claude n'a pas encore répondu au dernier message"
    return ""


# Les boutons d'app d'un « wrap_up » n'ont pas de libellé : ce qu'ils font, en clair.
BOUTONS_APP = {"commit": "commiter", "create_pr": "ouvrir la PR", "merge": "merger", "verify": "vérifier",
               "fix_ci": "corriger la CI", "address_comments": "traiter les commentaires",
               "resolve_conflicts": "résoudre les conflits", "archive": "archiver", "new_session": "nouvelle session"}


def premier_bouton(entree):
    """Le premier bouton proposé avec une question : la réponse que la session recommande, ou ""."""
    actions = entree.get("actions")
    if not isinstance(actions, list) or not actions or not isinstance(actions[0], dict):
        return ""
    a = actions[0]
    return str(BOUTONS_APP.get(a.get("action") or "") or a.get("label") or "").strip()


# Ce que l'app glisse dans une conversation sans que la personne l'ait écrit.
INJECTE = ("<system-reminder", "<task-notification", "<side-sessions-event", "<ci-monitor-event", "<cross-session-message",
           "<local-command", "Another Claude session sent")
# Qui a envoyé un message, d'après l'app : la personne elle-même, ou un bouton qu'elle a pressé.
DE_LA_PERSONNE = ("human", "plugin")


def message_de_la_personne(ligne, blocs):
    """Ce message vient-il de la personne ? Pas un retour d'outil, pas un message d'une autre session,
    pas une notification de tâche, pas un rappel glissé par l'app : rien de cela ne répond à une question."""
    origine = ligne.get("origin")
    genre = origine.get("kind") if isinstance(origine, dict) else None
    if genre and genre not in DE_LA_PERSONNE:
        return False
    if not genre and ligne.get("isMeta"):
        return False
    textes = [str(b.get("text") or "").strip() for b in blocs if isinstance(b, dict) and b.get("type") == "text"]
    return any(x and not x.startswith(INJECTE) for x in textes)


def fin_de_transcription(chemin, octets, lus=None):
    """Les lignes de la fin d'une transcription (`octets` depuis la fin), ou None si illisible.
    `lus` : ce qui a déjà été lu pendant ce passage, pour ne lire chaque fichier qu'une fois."""
    cle = (chemin, octets)
    if lus is not None and cle in lus:
        return lus[cle]
    try:
        with open(chemin, "rb") as f:
            f.seek(0, 2)
            taille = f.tell()
            f.seek(max(0, taille - octets))
            lignes = f.read().decode("utf-8", "replace").splitlines()
    except Exception:
        lignes = None
    if lus is not None:
        lus[cle] = lignes
    return lignes


def chemins_de(d, transcriptions=None):
    cli = d.get("cliSessionId")
    if not cli:
        return []
    return transcriptions(cli) if transcriptions else glob.glob(os.path.join(HOME, ".claude", "projects", "*", f"{cli}.jsonl"))


def reponses_proposees(entree):
    """Les réponses qu'une session propose avec sa question : les boutons qui ont un libellé et ne
    sont pas un bouton d'app (pas de champ « action »), dans l'ordre ; le premier est sa recommandation."""
    actions = entree.get("actions")
    if not isinstance(actions, list):
        return []
    return [str(a.get("label")).strip() for a in actions
            if isinstance(a, dict) and not a.get("action") and str(a.get("label") or "").strip()]


def derniere_demande(d, transcriptions=None, octets=1048576, encore=True, lus=None):
    """La question que la session a laissée à la personne à la fin de son dernier tour (son dernier
    « wrap_up » avec une question ou marqué bloquant), ou "" : s'il n'y en a pas, ou si un message est
    arrivé de la personne depuis. Lu dans la fin de la transcription, pour quand le résumé de l'app n'est plus à jour.
    Rend (question, recommandation, réponses proposées) : la recommandation est le premier bouton
    proposé avec la question, celui que la session met en avant, ou "" ; les réponses proposées sont
    ses boutons à libellé (voir `reponses_proposees`).
    `encore` : le résumé de l'app dit-il qu'elle attend toujours ? Sinon, une session qui a reparlé
    depuis sa question (un tour de plus, après un message qui n'est pas de la personne) sans la
    reposer ne l'attend plus : elle a dit autre chose depuis."""
    rien = ("", "", [])
    for chemin in chemins_de(d, transcriptions):
        lignes = fin_de_transcription(chemin, octets, lus)
        if lignes is None:
            continue
        # En remontant : la session a-t-elle écrit quelque chose, puis a-t-elle reparlé après
        # un message reçu (d'une autre session, d'une tâche) depuis sa question ?
        texte_vu, reparle = False, False
        for ligne in reversed(lignes):
            if '"user"' not in ligne and '"assistant"' not in ligne:
                continue
            try:
                x = json.loads(ligne)
            except Exception:
                continue
            c = (x.get("message") or {}).get("content")
            if x.get("type") == "user":
                blocs = c if isinstance(c, list) else [{"type": "text", "text": c or ""}]
                # Un message de la personne après la question : elle n'attend plus.
                if message_de_la_personne(x, blocs):
                    return rien
                if texte_vu and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in blocs):
                    reparle = True
            elif x.get("type") == "assistant" and isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and str(b.get("name") or "").endswith("wrap_up"):
                        e = b.get("input") or {}
                        if (e.get("ask") or e.get("blocked")) and reparle and not encore:
                            return rien
                        if e.get("ask") or e.get("blocked"):
                            return (str(e.get("ask") or e.get("recap") or "elle attend ta réponse"), premier_bouton(e),
                                    reponses_proposees(e))
                        return rien
                if any(isinstance(b, dict) and b.get("type") == "text" and str(b.get("text") or "").strip() for b in c):
                    texte_vu = True
    return rien


PARLE_DE_MERGE = re.compile(r"merg|fusion", re.I)


def question_encore_ouverte(resume, propres):
    """Une session dont les PR sont toutes mergées ou fermées attend-elle encore une réponse ? Non si
    sa question ne cite que ces PR-là (les merger, y poser un accord : c'est réglé), ni si elle ne
    parle que d'un merge sans en citer aucune. `resume` : le résumé de l'app, ou le texte de la question."""
    texte = resume if isinstance(resume, str) else str(resume.get("needs_action") or resume.get("status_detail") or "")
    citees = re.findall(r"#(\d+)", texte)
    if not citees:
        return not PARLE_DE_MERGE.search(texte)
    siennes = {str(p.get("prNumber")) for p in propres}
    return any(n not in siennes for n in citees)


# Une commande qui ouvre une revue Plannotator (et pas « plannotator sessions », ni une aide).
LANCE_REVUE = re.compile(r"(?:^|[\s;&|(])plannotator\s+(annotate-last|annotate|review|last)\b")
DECISION = re.compile(r'"decision"\s*:\s*"(approved|annotated|dismissed)"')
# L'accusé d'une commande lancée en tâche de fond : son identifiant et son fichier de sortie.
ACCUSE_FOND = re.compile(r"with ID:\s*([\w-]+)\.?(?:\s*Output is being written to:\s*(\S+?\.output))?")
# Les options de Plannotator qui prennent une valeur : celle-ci n'est pas ce qui est relu.
OPTIONS_A_VALEUR = {"--title", "--result-file", "--browser", "--base", "--diff-type", "--patch-file"}
# Un texte qui parle de la revue Plannotator : son nom, ou le bouton « Approve » (le mot entier, avec
# sa majuscule). « relecture », « review » ou « approved » se lisent aussi à propos d'une PR.
PARLE_DE_REVUE = re.compile(r"(?i:plannotator)|\bApprove\b")


def lancement_revue(commande):
    """Une commande Bash qui ouvre une revue -> (type, cible), ou None."""
    m = LANCE_REVUE.search(commande or "")
    if not m or "--help" in commande:
        return None
    if m.group(1) == "review":
        return "Relecture avant commit", ""
    cible = ""
    if m.group(1) == "annotate":
        reste = commande[m.end():]
        try:
            mots = shlex.split(reste)
        except ValueError:
            mots = reste.split()
        sauter = False
        for mot in mots:
            if sauter:
                sauter = False
                continue
            # La commande s'arrête là (enchaînement, tube, redirection).
            if mot.startswith(("&", "|", ";", ">", "<")):
                break
            if mot in OPTIONS_A_VALEUR:
                sauter = True
                continue
            if mot and not mot.startswith("-"):
                cible = os.path.basename(mot.rstrip(";&|").rstrip("/"))
                break
    return "Document à annoter", cible


def textes_du_resultat(b):
    c = b.get("content")
    if isinstance(c, list):
        return " ".join(str(x.get("text") or "") for x in c if isinstance(x, dict))
    return str(c or "")


def derniere_revue(d, transcriptions=None, octets=1048576, lus=None):
    """La dernière revue Plannotator lancée par la session, quand elle s'est terminée sans décision :
    {"etat": "fermee" | "interrompue", "quand": ms, "type", "cible", "enParle"}, sinon None.
    « fermee » : Plannotator a rendu « dismissed » (dernier onglet fermé), lu dans le retour de la revue
    ou dans un outil qui lit sa sortie ; « quand » est l'heure de ce retour. « interrompue » : la tâche
    de fond s'est arrêtée sans finir, ou aucun retour n'est jamais arrivé ; « quand » est l'heure du
    lancement. Une tâche de fond arrêtée par la session elle-même (TaskStop, KillShell…) : elle a
    fermé sa revue, plus rien n'est attendu.
    « enParle » : le dernier « wrap_up » de la session depuis le lancement parle-t-il de la revue ?
    None s'il n'y en a pas eu."""
    for chemin in chemins_de(d, transcriptions):
        lignes = fin_de_transcription(chemin, octets, lus)
        if not lignes or not any("plannotator" in l for l in lignes):
            continue
        lance = None
        for ligne in lignes:
            if '"user"' not in ligne and '"assistant"' not in ligne and "<task-notification" not in ligne:
                continue
            suivis = lance["suivis"] if lance else ()
            # Seules les lignes qui peuvent compter sont décodées.
            if '"assistant"' in ligne and '"tool_use"' in ligne and (
                    "plannotator" in ligne or (lance and "wrap_up" in ligne)
                    or any(v and v in ligne for v in (lance or {}).get("traces", ()))):
                pass
            elif '"user"' in ligne and '"tool_result"' not in ligne:
                pass
            elif lance and any(i and i in ligne for i in suivis):
                pass
            else:
                continue
            try:
                x = json.loads(ligne)
            except Exception:
                continue
            quand = iso_ms(x.get("timestamp") or "")
            c = (x.get("message") or {}).get("content")
            if x.get("type") == "assistant" and isinstance(c, list):
                for b in c:
                    if not isinstance(b, dict) or b.get("type") != "tool_use":
                        continue
                    entree = b.get("input") or {}
                    nom = str(b.get("name") or "")
                    revue = lancement_revue(str(entree.get("command") or "")) if nom == "Bash" else None
                    if revue:
                        lance = {"id": b.get("id"), "quand": quand, "type": revue[0], "cible": revue[1],
                                 "etat": "attente", "retour": False, "traces": [], "tache": "", "suivis": {b.get("id")},
                                 "fin": 0, "parle": None}
                    elif lance and nom.endswith("wrap_up"):
                        # Ce que la session a dit depuis le lancement : parle-t-elle encore de la revue ?
                        dit = f"{entree.get('ask') or ''} {entree.get('recap') or ''}"
                        lance["parle"] = bool(PARLE_DE_REVUE.search(dit))
                    elif lance and lance["tache"] and ("Stop" in nom or "Kill" in nom) and lance["tache"] in json.dumps(entree):
                        # Elle a arrêté elle-même la tâche de sa revue : plus rien n'est attendu.
                        lance["retour"] = True
                        if lance["etat"] in ("attente", "rendue"):
                            lance["etat"] = "fini"
                    elif lance and any(v and v in json.dumps(entree) for v in lance["traces"]):
                        # Un outil qui lit la sortie de la tâche de fond : son résultat peut porter la décision.
                        lance["suivis"].add(b.get("id"))
                continue
            if not lance and x.get("type") != "user":
                continue
            blocs = c if isinstance(c, list) else [{"type": "text", "text": c or ""}]
            if x.get("type") == "user" and message_de_la_personne(x, blocs):
                lance = None
                continue
            if not lance:
                continue
            # La notification de fin de la tâche de fond du lancement, où qu'elle soit.
            if "<task-notification" in ligne and lance["id"] in ligne and x.get("type") != "assistant":
                statut = re.search(r"<status>([^<\\]+)</status>", ligne)
                lance["retour"] = True
                if lance["etat"] == "attente":
                    lance["etat"] = "rendue" if statut and statut.group(1) == "completed" else "interrompue"
                continue
            for b in blocs:
                if not isinstance(b, dict) or b.get("type") != "tool_result" or b.get("tool_use_id") not in lance["suivis"]:
                    continue
                texte = textes_du_resultat(b)
                if b.get("tool_use_id") == lance["id"]:
                    if "running in background" in texte:
                        # Lancée en tâche de fond : ce n'est qu'un accusé, la revue attend toujours.
                        accuse = ACCUSE_FOND.search(texte)
                        lance["traces"] = [v for v in accuse.groups() if v] if accuse else []
                        lance["tache"] = accuse.group(1) if accuse else ""
                        continue
                    lance["retour"] = True
                m = DECISION.search(texte)
                if lance["etat"] not in ("attente", "rendue"):
                    continue
                if m and m.group(1) == "dismissed":
                    lance["etat"], lance["fin"] = "fermee", quand
                elif m or b.get("tool_use_id") == lance["id"]:
                    lance["etat"] = "fini"
        if not lance:
            return None
        sortie = {"type": lance["type"], "cible": lance["cible"], "enParle": lance["parle"]}
        if lance["etat"] == "fermee":
            return {"etat": "fermee", "quand": lance["fin"], **sortie}
        if lance["etat"] == "interrompue" or (lance["etat"] == "attente" and not lance["retour"]):
            return {"etat": "interrompue", "quand": lance["quand"], **sortie}
        return None
    return None


ACCORDS_DEFAUT = ["merg", "fusionn", "push", "pouss", "commit", "déploi", "deploy", "publie", "publica", "publish",
                  "supprim", "delet", "étiquette", "label", "release", "production", "en prod", "vers prod"]


def mots_accord(cfg):
    """Les débuts de mots qui font d'une question une demande d'accord (réglage « accordsDirects »),
    plus le label d'accord (« labelOk ») ; `false` ou une liste vide coupe la règle."""
    regle = cfg.get("accordsDirects", ACCORDS_DEFAUT)
    if regle is False or (isinstance(regle, list) and not regle):
        return []
    mots = [str(m) for m in regle if str(m).strip()] if isinstance(regle, list) else list(ACCORDS_DEFAUT)
    label = str(cfg.get("labelOk") or "").strip()
    return mots + [label] if label else mots


def demande_un_accord(textes, mots):
    """Un de ces textes contient-il un de ces débuts de mot, au début d'un mot, sans tenir compte de la casse ?"""
    if not mots:
        return False
    motif = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(m.strip()) for m in mots if m.strip()) + ")", re.I)
    return any(motif.search(t or "") for t in textes)


def classer_session(d, now, transcriptions=None, revues=None, accords=(), avec_revues=True):
    """Une session de l'app -> ce que le panneau en montre (champs choisis, jamais le fichier brut).
    `revues` : les revues Plannotator ouvertes par cette session. `accords` : les débuts de mots
    d'une question qui demande un accord (voir `mots_accord`). `avec_revues` : les revues ouvertes
    sont-elles lues ? Sans elles, rien ne dit qu'une revue n'est plus ouverte."""
    act = d.get("lastActivityAt") or 0
    edge = d.get("lastTurnEdgeAt") or 0
    s = d.get("postTurnSummary") or {}
    # Un résumé qui ne porte pas sur le dernier message ne dit plus rien de l'état.
    fresh = d.get("postTurnSummaryFor") == d.get("lastAssistantUuid")
    cat = s.get("status_category") if fresh else None
    depuis = f" depuis {date_courte(edge or act)[-5:]}" if (edge or act) else ""
    en_cours = tour_en_cours(d, now, transcriptions)
    if act > edge + 1500 and now - act < 15 * 60 * 1000:
        etat, raison = "travaille", "son tour est en cours"
    elif en_cours:
        etat, raison = "travaille", en_cours
    elif cat == "blocked" or d.get("interruptedAwaitingPerson"):
        etat, raison = "attend toi", f"elle t'a posé une question{depuis}"
    elif cat == "review_ready" or (fresh and s.get("needs_action")):
        etat, raison = "à relire", f"son tour est fini{depuis}, elle a quelque chose à te montrer"
    elif cat == "completed":
        etat, raison = "fini", f"elle a dit avoir terminé{depuis}"
    else:
        etat, raison = "inactif", f"rien de neuf{depuis}, et son dernier tour ne demande rien"
    # Ses propres PR sont toutes mergées ou fermées : le travail est livré, même si
    # son dernier message posait encore une question. C'est aussi ce que l'app appelle « done ».
    propres = [p for p in (d.get("prs") or []) if p.get("own")]
    livree = bool(propres) and all((p.get("state") or "").upper() in LIVREES for p in propres)
    # Son dernier tour s'est fini sur une question à la personne, il y a moins de trois jours : elle
    # attend, même si le résumé de l'app n'est plus à jour et même si ses PR sont mergées.
    demande, reco, choix = "", "", []
    # Le passage ne lit chaque fin de transcription qu'une fois.
    lus = {}
    # Des tâches de fond qui tournent ne cachent pas une question : seul son propre tour en cours le fait.
    actif = act > edge + 1500 and now - act < 15 * 60 * 1000
    tour_fini = etat != "travaille" or (not actif and not tour_en_cours(d, now, transcriptions, fond=False))
    if tour_fini and act and now - act < 3 * JOUR:
        # Résumé de l'app à jour et qui ne dit pas « bloquée » : elle n'attend plus si elle a reparlé depuis.
        demande, reco, choix = derniere_demande(d, transcriptions, encore=cat == "blocked" or not fresh, lus=lus)
    # Ses PR sont toutes mergées ou fermées, et la question ne portait que sur elles : réglée.
    reglee = bool(demande) and livree and not question_encore_ouverte(demande, propres)
    if reglee:
        demande, reco, choix = "", "", []
    if demande:
        etat, raison = "attend toi", f"son dernier tour s'est fini sur une question pour toi{depuis}"
    elif livree and etat in ("attend toi", "à relire", "inactif") and not (
            not reglee and cat == "blocked" and act and now - act < 3 * JOUR and question_encore_ouverte(s, propres)):
        etat, raison = "fini", "ses PR sont toutes mergées ou fermées"
    question = demande or (str(s.get("needs_action") or s.get("status_detail") or "") if fresh else "")
    plus = {}
    if revues:
        # Une revue ouverte attend la décision de la personne, même si la session paraît travailler
        # (la revue tourne en tâche de fond).
        etat, raison = "attend toi", "elle a ouvert une revue Plannotator et attend ta décision"
        plus["revues"] = [{k: r.get(k) for k in ("port", "url", "type", "titre", "cible")} for r in revues]
    elif avec_revues and tour_fini and etat != "fini" and act and now - act < 14 * JOUR:
        fermee = derniere_revue(d, transcriptions, lus=lus)
        # Interrompue sans aucun retour : Plannotator met un instant à écrire le fichier de sa revue.
        if fermee and fermee["etat"] == "interrompue" and now - fermee["quand"] <= 60_000:
            fermee = None
        # Gardée seulement si la session en parle : son dernier « wrap_up » depuis le lancement,
        # sinon sa question.
        if fermee and (fermee["enParle"] if fermee["enParle"] is not None else PARLE_DE_REVUE.search(question)):
            etat = "attend toi"
            raison = "sa revue Plannotator s'est " + ("fermée" if fermee["etat"] == "fermee" else "arrêtée") + " sans décision"
            plus["revueFermee"] = {"etat": fermee["etat"], "quand": date_courte(fermee["quand"]).replace(" ", " à ", 1),
                                   "type": fermee["type"], "cible": fermee["cible"][:80]}
    if etat == "attend toi" and not plus:
        # Merger, pousser, poser un accord : cela se répond dans la session, pas d'un clic.
        plus["direct"] = demande_un_accord([question, reco, *choix], accords)
    return {
        "id": d.get("sessionId"),
        # L'identifiant Claude de la session : ce que « qct » attend pour la résumer.
        "cli": d.get("cliSessionId") or "",
        "titre": (d.get("title") or "Sans titre")[:80],
        "etat": etat,
        # Pourquoi cet état : ce que le panneau dit au survol de la pastille.
        "raison": raison,
        "detail": masque(question[:300]),
        # Ce que la session recommande de répondre à sa question (le premier bouton qu'elle proposait).
        "reco": masque(reco[:80]),
        # La question affichée est-elle celle qu'elle a posée en fin de tour ? Sinon elle vient du résumé
        # de l'app, et une recommandation lue ailleurs (son résumé express) peut répondre à une autre question.
        "posee": bool(demande),
        # Les réponses qu'elle propose avec sa question, dans l'ordre (la première est sa recommandation).
        "choix": [masque(c[:60]) for c in choix[:4]],
        # Ses propres PR sont toutes mergées ou fermées : les merger, c'était déjà valider son travail.
        "livree": livree,
        # Ses propres PR encore ouvertes : quand elle n'attend que leur merge, c'est la ligne de la PR qui compte.
        "prsOuvertes": [p.get("prNumber") for p in propres if p.get("prNumber") and (p.get("state") or "").upper() == "OPEN"],
        "minutes": int((now - act) / 60000) if act else None,
        "activite": act or None,
        "date": date_courte(act),
        "favori": bool(d.get("isStarred")),
        # La personne a-t-elle ouvert la session depuis la fin de son dernier tour ?
        "vu": bool(d.get("isArchived")) or (d.get("lastFocusedAt") or 0) >= (edge or act),
        **plus,
    }


def a_faire(dossier):
    """La liste « À faire » de la personne (« a-faire.json », à côté des réglages) : ce qu'elle a mis
    de côté pour plus tard. Chaque entrée : id, texte, et au besoin detail, pour (AAAA-MM-JJ), session."""
    try:
        liste = json.load(open(os.path.join(dossier, "a-faire.json")))
    except Exception:
        return []
    sortie = []
    for i, x in enumerate(liste if isinstance(liste, list) else []):
        if not isinstance(x, dict) or not str(x.get("texte") or "").strip():
            continue
        sortie.append({"id": str(x.get("id") or i), "texte": str(x["texte"]).strip()[:200],
                       "detail": str(x.get("detail") or "")[:2000], "pour": str(x.get("pour") or "")[:10],
                       "session": str(x.get("session") or "")})
    return sortie


TYPES_REVUE = {"plan": "Plan à valider", "review": "Relecture avant commit", "annotate": "Document à annoter"}


def dossier_plannotator(cfg, env=None):
    """Le dossier de données de Plannotator (réglage « plannotator », sinon l'endroit habituel), ou ""
    quand le réglage vaut false ou qu'il n'y en a pas."""
    env = os.environ if env is None else env
    regle = cfg.get("plannotator")
    if regle is False:
        return ""
    if isinstance(regle, str) and regle.strip():
        return os.path.expanduser(regle.strip())
    if env.get("PLANNOTATOR_DATA_DIR"):
        return env["PLANNOTATOR_DATA_DIR"]
    maison = os.path.join(HOME, ".plannotator")
    if os.path.isdir(maison):
        return maison
    return os.path.join(env["XDG_DATA_HOME"], "plannotator") if env.get("XDG_DATA_HOME") else ""


def vivant(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except Exception:
        return False


def sessions_par_cli():
    """Les sessions de l'app, par identifiant Claude."""
    connues = {}
    for f in glob.glob(os.path.join(SESSIONS, "*", "*", "local_*.json")):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        if d.get("cliSessionId"):
            connues[d["cliSessionId"]] = d
    return connues


def phrase_courte(texte, maxi=300):
    """Un message ramené à une phrase lisible dans le panneau : sans marques de mise en forme, coupé
    à la fin d'une phrase quand il y en a une, sinon à un mot, avec « … »."""
    t = re.sub(r"[*`]+|(?<!\w)_+|_+(?!\w)|(?:^|(?<=\s))[#>]+\s", "", texte)
    t = " ".join(t.split())
    if len(t) <= maxi:
        return t
    debut = t[:maxi]
    fin = max(debut.rfind(". "), debut.rfind(" : "), debut.rfind(" ; "))
    if fin > maxi // 2:
        return debut[:fin + 1].rstrip(" :;")
    return debut[:debut.rfind(" ")].rstrip(",;: ") + "…"


def titre_du_fichier(chemin):
    """Le premier titre d'un document relu (« # … »), ou "" : ce que le document dit de lui-même."""
    if not os.path.isfile(chemin) or os.path.getsize(chemin) > 2 * 1024 * 1024:
        return ""
    try:
        with open(chemin, encoding="utf-8", errors="replace") as f:
            for _ in range(40):
                ligne = f.readline()
                if not ligne:
                    break
                if ligne.startswith("#"):
                    return ligne.lstrip("#").strip()
    except Exception:
        pass
    return ""


def titre_et_cible(target):
    """Ce qui est relu (« target », plusieurs fichiers joints par « , ») -> (titre, cible) : le premier
    titre « # » trouvé, dans la cible entière puis dans chaque morceau ; et le nom du premier fichier
    ou dossier, suivi de « (+N) » quand il y en a d'autres."""
    target = str(target or "").strip()
    morceaux = [m.strip() for m in target.split(",") if m.strip()] if target else []
    titre = ""
    for chemin in [target] + (morceaux if len(morceaux) > 1 else []):
        titre = titre_du_fichier(chemin) if chemin else ""
        if titre:
            break
    cible = os.path.basename(morceaux[0].rstrip("/")) if morceaux else ""
    if len(morceaux) > 1:
        cible += f" (+{len(morceaux) - 1})"
    return titre, cible


def revues(dossier, dossier_reglages="", en_vie=vivant, connues=sessions_par_cli):
    """Les revues Plannotator ouvertes : Plannotator tient un fichier par revue (« sessions/<pid>.json »).
    Pour chacune : son type, son adresse, la session Claude qui l'a lancée (« cli » : son identifiant
    Claude, pour la rattacher à sa ligne), le titre du document relu et le nom de ce qui est relu.
    Une revue dont le processus ne tourne plus n'est pas listée."""
    if not dossier:
        return []
    ouvertes = []
    for f in sorted(glob.glob(os.path.join(dossier, "sessions", "*.json"))):
        try:
            x = json.load(open(f))
        except Exception:
            continue
        if not isinstance(x, dict) or not x.get("url") or not en_vie(x.get("pid") or 0):
            continue
        ouvertes.append(x)
    if not ouvertes:
        return []
    # Leur titre et leur identifiant d'app.
    connues = connues()
    sortie = []
    for x in ouvertes:
        cli = str(x.get("hostSession") or "").split(":")[-1]
        d = connues.get(cli) or {}
        titre, cible = titre_et_cible(x.get("target"))
        mode = str(x.get("mode") or "")
        sortie.append({"port": x.get("port") or 0, "url": str(x["url"]), "type": TYPES_REVUE.get(mode, mode or "Revue"),
                       "session": (d.get("title") or "")[:80], "sessionId": d.get("sessionId") or "", "cli": cli,
                       "titre": masque(phrase_courte(titre, 120)), "cible": cible[:80]})
    return sortie


def revues_sans_ligne(ouvertes, listees):
    """Les revues qui ne sont sur la ligne d'aucune session listée (session inconnue, non listée, ou
    celle qui affiche le panneau), sans l'identifiant Claude qui servait au rattachement."""
    sur_une_ligne = {s.get("cli") for s in listees if s.get("revues") and s.get("cli")}
    return [{k: v for k, v in r.items() if k != "cli"} for r in ouvertes if r.get("cli") not in sur_une_ligne]


def est_suivie(titre, prefixes):
    """Vrai si le titre commence par l'un des débuts à suivre (réglage « suivre »), sans tenir compte de la casse."""
    t = str(titre or "").strip().lower()
    return any(t.startswith(str(p).strip().lower()) for p in prefixes if str(p).strip())


def auteurs_des_pr(titres=None):
    """Pour chaque PR, la session qui l'a ouverte (la plus récente), archivée ou non : de quoi résumer
    le travail derrière une PR. {numéro: {"id", "cli", "activite"}}
    `titres` : un dict rempli au passage du vrai titre de chacune de ces sessions, par identifiant."""
    out = {}
    for f in glob.glob(os.path.join(SESSIONS, "*", "*", "local_*.json")):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        if not d.get("cliSessionId"):
            continue
        for p in d.get("prs") or []:
            n = p.get("prNumber")
            if not p.get("own") or not n:
                continue
            act = d.get("lastActivityAt") or 0
            if str(n) not in out or act > out[str(n)]["activite"]:
                out[str(n)] = {"id": d.get("sessionId"), "cli": d.get("cliSessionId"), "activite": act}
                if titres is not None:
                    titres[d.get("sessionId")] = d.get("title") or ""
    return out


def etat_fini_non_vu(s):
    return s.get("etat") == "fini" and s.get("vu") is False


def surnom_epingle(titre, epingles):
    """Le surnom d'une session épinglée en haut du tableau (réglage « epingles » : [{"titre": début, "nom": surnom}]), ou ""."""
    for e in epingles or []:
        if isinstance(e, dict) and est_suivie(titre, [e.get("titre")]):
            return str(e.get("nom") or titre)
    return ""


def est_prioritaire(titre, mots):
    """Le titre contient-il un des mots de « priorites.json », en mot entier, sans tenir compte de la casse ?"""
    t = str(titre or "")
    return any(re.search(r"(?<!\w)" + re.escape(m) + r"(?!\w)", t, re.I) for m in mots or () if m)


PRIORITES_TITRE = "Priorités"
PRIORITES_ILLISIBLE = {"erreur": "priorites.json illisible"}
VERROUS_MAX = 8
JOUR_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def entier_positif(v):
    """Un numéro de ticket ou de PR : un entier (ou des chiffres), sinon None."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int) and v > 0:
        return v
    if isinstance(v, str) and v.strip().isdigit() and int(v) > 0:
        return int(v)
    return None


def source_verrou(v):
    """La source d'un verrou, la première reconnue dans cet ordre : workflow, issue, pr, fait. None sinon."""
    if isinstance(v.get("workflow"), str) and v["workflow"].strip():
        branche = v.get("branche")
        return {"workflow": v["workflow"].strip(), "branche": branche.strip() if isinstance(branche, str) else ""}
    if entier_positif(v.get("issue")):
        return {"issue": entier_positif(v.get("issue"))}
    if entier_positif(v.get("pr")):
        return {"pr": entier_positif(v.get("pr"))}
    if isinstance(v.get("fait"), bool):
        depuis = v.get("depuis")
        valide = isinstance(depuis, str) and JOUR_ISO.match(depuis.strip())
        if valide:
            try:
                datetime.strptime(depuis.strip(), "%Y-%m-%d")
            except ValueError:
                valide = False
        return {"fait": v["fait"], "depuis": depuis.strip() if valide else ""}
    return None


def lire_priorites(dossier):
    """Le fichier « priorites.json », à côté des réglages : None s'il n'existe pas, PRIORITES_ILLISIBLE s'il ne
    se lit pas (JSON faux, pas un objet), sinon {"titre", "mots", "verrous", "replierLeReste"}. Une valeur de
    mauvais type est ignorée ; au plus VERROUS_MAX verrous, ceux qui ont un texte."""
    try:
        with open(os.path.join(dossier, "priorites.json"), encoding="utf-8") as f:
            x = json.load(f)
    except FileNotFoundError:
        return None
    except Exception:
        return dict(PRIORITES_ILLISIBLE)
    if not isinstance(x, dict):
        return dict(PRIORITES_ILLISIBLE)
    titre = x.get("titre")
    titre = titre.strip() if isinstance(titre, str) and titre.strip() else PRIORITES_TITRE
    mots = [m.strip() for m in x.get("mots") or [] if isinstance(m, str) and m.strip()] if isinstance(x.get("mots"), list) else []
    verrous = []
    for v in x.get("verrous") if isinstance(x.get("verrous"), list) else []:
        if not isinstance(v, dict) or not isinstance(v.get("texte"), str) or not v["texte"].strip():
            continue
        verrous.append({"texte": masque(v["texte"].strip()[:120]), "source": source_verrou(v)})
        if len(verrous) >= VERROUS_MAX:
            break
    return {"titre": masque(titre[:60]), "mots": mots, "verrous": verrous, "replierLeReste": x.get("replierLeReste") is True}


# Les conclusions d'un passage de workflow qui le font échouer.
WORKFLOW_ECHEC = ("failure", "timed_out", "startup_failure", "action_required")
# Celles d'un passage qu'on ignore : il n'a rien vérifié.
WORKFLOW_IGNORE = ("cancelled", "skipped")


def gh_json(argv, lancer):
    """Lance une commande `gh` (20 s au plus) et lit sa réponse JSON ; None si elle échoue ou ne se lit pas."""
    code, txt = lancer(argv, timeout=20)
    if code != 0:
        return None
    try:
        return json.loads(txt or "")
    except Exception:
        return None


def le_jj_mm(ms):
    """« le jj/mm à HH:MM », dans le fuseau réglé."""
    return "le " + date_courte(ms).replace(" ", " à ", 1)


def etat_workflow(passages):
    """Les passages d'un workflow (gh run list) -> (état, détail, url)."""
    garde = [p for p in passages if isinstance(p, dict)
             and str(p.get("conclusion") or "").lower() not in WORKFLOW_IGNORE]
    if not garde:
        return "inconnu", "aucun passage", ""
    for p in garde:
        p["_ms"] = iso_ms(str(p.get("createdAt") or ""))
    dernier = max(garde, key=lambda p: p["_ms"])
    # Un même lancement produit plusieurs passages : ceux des deux minutes avant le plus récent comptent avec lui.
    lancement = [p for p in garde if p["_ms"] >= dernier["_ms"] - 120_000]
    quand, url = le_jj_mm(dernier["_ms"]), str(dernier.get("url") or "")
    if any(str(p.get("status") or "").lower() != "completed" for p in lancement):
        return "cours", f"en cours depuis {quand}", url
    conclusions = [str(p.get("conclusion") or "").lower() for p in lancement]
    if any(c in WORKFLOW_ECHEC for c in conclusions):
        return "bloque", f"rouge depuis {quand}", url
    if all(c == "success" for c in conclusions):
        return "leve", f"verte depuis {quand}", url
    # Une autre issue (neutre, périmée…) ne dit pas que la voie est libre.
    return "inconnu", f"résultat inconnu {quand}", url


def etat_verrou(v, repo, lancer=None):
    """Un verrou lu dans « priorites.json » -> {"texte", "etat", "detail", "url"}. Ce qui ne se lit pas est
    « inconnu », jamais « levé »."""
    lancer = lancer or run
    src = v.get("source")
    sortie = lambda etat, detail, url="": {"texte": v.get("texte", ""), "etat": etat, "detail": detail, "url": url}
    if not src:
        return sortie("inconnu", "source inconnue")
    if "fait" in src:
        detail = "fait" if src["fait"] else "à faire"
        if src.get("depuis"):
            a, m, j = src["depuis"].split("-")
            detail += f", noté le {j}/{m}"
        return sortie("leve" if src["fait"] else "bloque", detail)
    if not repo:
        return sortie("inconnu", "aucun dépôt réglé")
    muet = sortie("inconnu", "GitHub ne répond pas")
    if "issue" in src:
        n = src["issue"]
        x = gh_json(["gh", "issue", "view", str(n), "--repo", repo, "--json", "state,url"], lancer)
        if not isinstance(x, dict):
            return muet
        etat = str(x.get("state") or "").upper()
        if etat == "OPEN":
            return sortie("bloque", f"ticket #{n} ouvert", str(x.get("url") or ""))
        if etat == "CLOSED":
            return sortie("leve", f"ticket #{n} fermé", str(x.get("url") or ""))
        return muet
    if "pr" in src:
        n = src["pr"]
        x = gh_json(["gh", "pr", "view", str(n), "--repo", repo, "--json", "state,url"], lancer)
        if not isinstance(x, dict):
            return muet
        etat, url = str(x.get("state") or "").upper(), str(x.get("url") or "")
        if etat == "MERGED":
            return sortie("leve", f"PR #{n} mergée", url)
        if etat == "OPEN":
            return sortie("bloque", f"PR #{n} pas encore mergée", url)
        if etat == "CLOSED":
            return sortie("bloque", f"PR #{n} fermée sans merge", url)
        return muet
    argv = ["gh", "run", "list", "--repo", repo, "--workflow", src["workflow"]]
    if src.get("branche"):
        argv += ["--branch", src["branche"]]
    x = gh_json(argv + ["--limit", "10", "--json", "status,conclusion,createdAt,url"], lancer)
    if not isinstance(x, list):
        return muet
    return sortie(*etat_workflow(x))


def priorites_sortie(lu, repo, avec_github, lancer=None):
    """Ce que la sortie dit des priorités : None sans fichier ; l'erreur s'il est illisible ; sinon titre,
    replierLeReste et l'état des verrous, lus sur GitHub seulement avec `avec_github` (sinon `None` : le
    panneau garde les derniers connus). Les verrous sont lus en parallèle, chacun en 20 s au plus."""
    if lu is None:
        return None
    if "erreur" in lu:
        return dict(PRIORITES_ILLISIBLE)
    verrous = None
    if avec_github:
        with ThreadPoolExecutor(max_workers=VERROUS_MAX) as pool:
            verrous = list(pool.map(lambda v: etat_verrou(v, repo, lancer), lu["verrous"]))
    return {"titre": lu["titre"], "replierLeReste": lu["replierLeReste"], "verrous": verrous}


def marquer_prs(liste, auteurs, titres, mots):
    """Marque `prioritaire` chaque PR dont la session qui l'a ouverte est prioritaire (par son titre), ou dont
    le titre l'est. `auteurs` : voir `auteurs_des_pr` ; `titres` : le titre de chaque session, par identifiant."""
    if not mots:
        return
    for p in liste or []:
        a = (auteurs or {}).get(str(p.get("numero"))) or {}
        if est_prioritaire((titres or {}).get(a.get("id")), mots) or est_prioritaire(p.get("titre"), mots):
            p["prioritaire"] = True


def sessions(cli_id, suivre=(), vus=None, epingles=None, ouvertes=(), accords=(), avec_revues=True, mots=()):
    """`vus` : les sessions marquées « vue » depuis le panneau, {id: activité au moment du clic}.
    `ouvertes` : les revues Plannotator ouvertes, rattachées chacune à la ligne de sa session.
    `mots` : ceux de « priorites.json » ; une session dont le vrai titre en contient un est prioritaire."""
    out, me = [], {"favori": False}
    vus = vus or {}
    now = time.time() * 1000
    for f in glob.glob(os.path.join(SESSIONS, "*", "*", "local_*.json")):
        try:
            d = json.load(open(f))
        except Exception:
            continue
        if d.get("cliSessionId") == cli_id:
            # La session qui affiche le panneau : inutile de la lister chez elle, sauf si elle est suivie.
            me = {"favori": bool(d.get("isStarred")), "id": d.get("sessionId")}
            if not est_suivie(d.get("title"), suivre) and not surnom_epingle(d.get("title"), epingles):
                continue
        # Une session suivie (réglage « suivre ») reste au tableau même finie, même archivée.
        surnom = surnom_epingle(d.get("title"), epingles)
        suivie = est_suivie(d.get("title"), suivre) or bool(surnom)
        if d.get("isArchived") and not suivie:
            continue
        # Archivée et sans activité depuis trois jours : elle a fait son temps, même suivie.
        if d.get("isArchived") and now - (d.get("lastActivityAt") or 0) > 3 * JOUR:
            continue
        siennes = [r for r in ouvertes if d.get("cliSessionId") and r.get("cli") == d.get("cliSessionId")]
        s = classer_session(d, now, revues=siennes, accords=accords, avec_revues=avec_revues)
        s["suivi"] = suivie
        # Son vrai titre, pas son surnom d'épingle.
        if est_prioritaire(d.get("title"), mots):
            s["prioritaire"] = True
        if surnom:
            # Épinglée : tout en haut du tableau, sous son surnom.
            s["epingle"], s["titre"] = True, surnom
        # Archivée mais encore au travail ou en attente de toi : son vrai état prime.
        # Marquée « vue » depuis le panneau, et rien de neuf depuis : c'est vu.
        if vus.get(s["id"]) and vus.get(s["id"]) == s.get("activite"):
            s["vu"] = True
            if s["etat"] == "à relire":
                s["etat"], s["raison"] = "fini", "tu l'as marquée comme vue"
        # La session qui affiche le panneau est sous les yeux de la personne.
        if d.get("cliSessionId") == cli_id:
            s["vu"] = True
        if etat_fini_non_vu(s):
            s["raison"] = "elle a fini, et tu ne l'as pas ouverte depuis"
        # Archivée : son dernier tour est du passé, même s'il finissait sur une question. Seul un
        # travail encore en cours, ou une revue ouverte qui attend sa décision, garde son vrai état.
        if d.get("isArchived") and s["etat"] != "travaille" and not s.get("revues"):
            s["etat"], s["raison"] = "fini", "elle est archivée, et gardée ici parce que tu la suis"
            s.pop("revueFermee", None)
            s.pop("direct", None)
        out.append(s)
    rang = {"attend toi": 0, "travaille": 1, "à relire": 2, "fini": 3, "inactif": 4}
    out.sort(key=lambda x: (rang[x["etat"]], x["minutes"] if x["minutes"] is not None else 1e9))
    return out, me


def chemin_qct(cfg):
    """Le script « qct » (résumé express d'une session), s'il est installé.
    `"qct": false` dans les réglages le coupe ; un chemin le remplace."""
    voulu = cfg.get("qct", os.path.join(HOME, ".claude/skills/qct/qct"))
    if not voulu or not isinstance(voulu, str):
        return None
    chemin = os.path.expanduser(voulu)
    return chemin if os.path.isfile(chemin) and os.access(chemin, os.X_OK) else None


def essai_actif(cfg, now=None):
    """Le banc d'essai d'affichage : demandé, et pas au-delà de son heure limite (ms)."""
    try:
        limite = float(cfg.get("essaiJusqua") or 0)
    except Exception:
        limite = 0
    return bool(cfg.get("essai")) and (now or time.time() * 1000) < limite


def theme_sombre():
    """Le thème de l'app : son propre réglage, sinon celui du système."""
    mode = ""
    try:
        cfg = json.load(open(os.path.join(HOME, "Library/Application Support/Claude/config.json")))
        mode = str(cfg.get("userThemeMode") or "").lower()
    except Exception:
        pass
    if mode in ("dark", "light"):
        return mode == "dark"
    code, txt = run(["defaults", "read", "-g", "AppleInterfaceStyle"], timeout=5)
    return code == 0 and "dark" in txt.lower()


def ports_ecoute():
    _, txt = run(["lsof", "-nP", "-iTCP", "-sTCP:LISTEN"], timeout=15)
    ports = set()
    for line in txt.splitlines()[1:]:
        m = re.search(r":(\d+) \(LISTEN\)", line)
        if m:
            ports.add(int(m.group(1)))
    return ports


ROLES = {"web", "api", "redis", "files", "faketg", "worker", "db", "front", "back", "server", "app"}


def role_et_groupe(nom, port=None):
    """« essai-recette-api » -> ("api", "essai-recette") ; « web-integration-12 » -> ("web", "integration-12").
    Le port écrit dans le nom (« dev-main-3210 ») ne compte pas : « dev-main »."""
    mots = [m for m in re.split(r"[-_ ]+", str(nom or "").lower()) if m and m != str(port)]
    roles = [m for m in mots if m in ROLES]
    reste = [m for m in mots if m not in ROLES]
    return (roles[0] if roles else ""), ("-".join(reste) or str(nom or ""))


def entier(v):
    try:
        return int(v)
    except Exception:
        return None


def localhost(cfg, ecoute):
    """Toutes les piles connues : celles des réglages (« piles », gardées) puis celles de launch.json,
    chacune avec son groupe (une pile = web + API + …) et son rôle. `autres` : celles qui sont arrêtées."""
    try:
        entries = json.load(open(LAUNCH)).get("configurations", [])
    except Exception:
        entries = []
    by_name = {e.get("name"): e for e in entries}
    piles, vus = [], set()
    for p in cfg.get("piles", []):
        e = by_name.get(p.get("lanceur")) or {}
        port = entier(p.get("port") or e.get("port"))
        role, groupe = role_et_groupe(p.get("lanceur") or p.get("nom"))
        piles.append({
            "nom": p.get("nom") or e.get("name"),
            "lanceur": p.get("lanceur") if e else None,
            "port": port,
            "url": e.get("url") or f"http://localhost:{port}",
            "actif": port in ecoute,
            "epinglee": True,
            "dossier": p.get("dossier"),
            "commande": p.get("commande"),
            # Un nom de groupe donné dans les réglages réunit plusieurs ports sous une seule pastille.
            "groupe": p.get("groupe") or p.get("nom") or groupe,
            "role": p.get("role") or role,
        })
        vus.add(port)
    autres = 0
    for e in entries:
        port = entier(e.get("port"))
        if port is None or port in vus:
            continue
        role, groupe = role_et_groupe(e.get("name"), port)
        actif = port in ecoute
        piles.append({"nom": e.get("name"), "lanceur": e.get("name"), "port": port,
                      "url": e.get("url") or f"http://localhost:{port}", "actif": actif, "epinglee": False,
                      "groupe": groupe, "role": role})
        vus.add(port)
        autres += 0 if actif else 1
    return piles, autres


GARDE_ROUGE = ("failure", "cancelled", "timed_out", "error", "action_required", "startup_failure")
DEMANDE_ACCORD = re.compile(r"^\W*(requis|required|needed|nécessaire|obligatoire|à poser|oui|yes)\b", re.I)
ACCORD_ATTENDU = re.compile(r"(tant qu|until|en attente|waiting|attend)", re.I)
PAS_D_ACCORD = re.compile(r"(non requis|pas requis|not required|not needed|pas nécessaire|inutile|déjà posé)", re.I)


def accord_demande(corps, label):
    """Le texte d'une PR dit-il que l'accord de la personne (son label) est requis ? Oui si la rubrique
    au nom du label commence par « Requis », ou si une ligne qui cite le label dit qu'on l'attend
    (« tant que … pas posé »). « Non requis » : non."""
    if not label or not corps:
        return False
    nom = re.escape(label).replace(r"\-", r"[-\s_]?")
    rubrique = re.search(rf"^#+\s*{nom}\b[^\n]*\n+([^\n#][^\n]*)", corps, re.I | re.M)
    if rubrique:
        debut = rubrique.group(1).strip()
        return bool(DEMANDE_ACCORD.search(debut)) and not PAS_D_ACCORD.search(debut)
    for ligne in corps.splitlines():
        if ligne.lstrip().startswith("#") or not re.search(nom, ligne, re.I):
            continue
        if ACCORD_ATTENDU.search(ligne) and not PAS_D_ACCORD.search(ligne):
            return True
    return False


def prs(cfg, jours_ancien=3):
    """Les PR ouvertes du dépôt réglé (« repo »). Sans dépôt réglé : aucune. `None` : GitHub n'a pas répondu."""
    repo = str(cfg.get("repo") or "").strip()
    if not repo:
        return []
    # Réglages propres à chaque équipe, tous facultatifs :
    #   « garde » : un morceau du nom du contrôle qui doit être vert avant un merge ;
    #   « labelOk » : le label qui marque une PR approuvée ;
    #   « brancheProd » : la branche de production (ses PR ne se cochent qu'à la main).
    garde_nom = str(cfg.get("garde") or "").strip().lower()
    label_ok = str(cfg.get("labelOk") or "").strip()
    branche_prod = str(cfg.get("brancheProd") or "").strip()
    code, txt = run(["gh", "pr", "list", "--repo", repo, "--state", "open",
                     "--limit", "30", "--json", "number,title,url,labels,isDraft,statusCheckRollup,baseRefName,headRefName,updatedAt,mergeable,body"], timeout=40)
    if code != 0:
        return None
    out = []
    now = time.time() * 1000
    for p in json.loads(txt or "[]"):
        checks = p.get("statusCheckRollup") or []
        garde = None
        echec = False
        cours = False
        for c in checks:
            nom = c.get("name") or c.get("context") or ""
            concl = (c.get("conclusion") or c.get("state") or "").upper()
            statut = (c.get("status") or "").upper()
            if statut and statut != "COMPLETED":
                cours = True
            if concl in ("FAILURE", "ERROR", "TIMED_OUT", "CANCELLED"):
                echec = True
            if garde_nom and garde_nom in nom.lower():
                garde = "en cours" if statut and statut != "COMPLETED" else ("ok" if concl == "SUCCESS" else concl.lower() or "?")
        ci = "rouge" if echec else ("en cours" if cours else ("vert" if checks else "aucune"))
        a_le_label = bool(label_ok) and any(l.get("name") == label_ok for l in p.get("labels", []))
        out.append({
            "numero": p["number"], "titre": p["title"][:90], "url": p["url"],
            "garde": (garde or "absente") if garde_nom else "non demandée",
            "ci": ci, "brouillon": p.get("isDraft", False),
            "ownerOk": a_le_label,
            # L'accord de la personne est demandé (par le texte de la PR, ou par une garde rouge) et pas posé.
            "okRequis": bool(label_ok) and not a_le_label and not p.get("isDraft", False)
                        and (garde in GARDE_ROUGE or accord_demande(p.get("body") or "", label_ok)),
            "base": p.get("baseRefName"),
            "prod": bool(branche_prod) and p.get("baseRefName") == branche_prod,
            "branche": p.get("headRefName"),
            "maj": iso_ms(p.get("updatedAt") or ""),
            "date": date_courte(iso_ms(p.get("updatedAt") or "")),
            # UNKNOWN (GitHub n'a pas encore calculé) n'est pas un conflit.
            "conflit": p.get("mergeable") == "CONFLICTING",
            # GitHub n'a pas encore dit si elle est mergeable (juste après un push ou un merge voisin).
            "calcul": p.get("mergeable") == "UNKNOWN",
            # Pas touchée depuis des jours. Le panneau ne range à part que celles qui seraient « bloquées ».
            "ancien": est_ancien(iso_ms(p.get("updatedAt") or ""), now, jours_ancien),
        })
    return out


def dossier_entree(e):
    """Le dossier où une entrée de launch.json démarre son serveur : un argument qui est un chemin absolu
    (espaces compris), ou le dossier d'un « cd … && » dans une commande shell."""
    args = e.get("runtimeArgs") or []
    if not isinstance(args, list):
        args = [str(args)]
    for a in args:
        a = str(a)
        m = re.search(r"\bcd\s+(['\"]?)(/.+?)\1\s*(&&|;|$)", a)
        if m:
            return m.group(2)
        if a.startswith("/"):
            return a
    return None


def branches_fermees(cfg):
    """Les branches dont les PR sont toutes mergées ou fermées. `None` : pas de dépôt réglé, ou GitHub muet."""
    repo = str(cfg.get("repo") or "").strip()
    if not repo:
        return None
    code, txt = run(["gh", "pr", "list", "--repo", repo, "--state", "all", "--limit", "200",
                     "--json", "headRefName,baseRefName,state"], timeout=40)
    if code != 0:
        return None
    ouvertes, fermees, bases = set(), set(), {"main", "master", "HEAD"}
    for p in json.loads(txt or "[]"):
        (ouvertes if p.get("state") == "OPEN" else fermees).add(p.get("headRefName"))
        # Une branche qui sert de base (dev, main…) vit toujours, même après une release mergée.
        bases.add(p.get("baseRefName"))
    return fermees - ouvertes - bases


def orphelines(piles, fermees, entrees=None):
    """Les ports des piles qui tournent alors que leur worktree n'a plus de PR ouverte (mergée ou fermée),
    ou que leur dossier n'existe plus. Les piles épinglées dans les réglages sont gardées."""
    if entrees is None:
        try:
            entrees = json.load(open(LAUNCH)).get("configurations", [])
        except Exception:
            entrees = []
    par_nom = {e.get("name"): e for e in entrees}
    out = []
    for p in piles:
        if not p.get("actif") or p.get("epinglee"):
            continue
        e = par_nom.get(p.get("lanceur")) or {}
        dossier = dossier_entree(e)
        if not dossier:
            continue
        if not os.path.exists(dossier):
            out.append(p["port"])
            continue
        if fermees:
            code, br = run(["git", "-C", dossier, "rev-parse", "--abbrev-ref", "HEAD"], timeout=5)
            if code == 0 and br.strip() in fermees:
                out.append(p["port"])
    return out


def etats_pr(cfg, numeros):
    """L'état sur GitHub (OPEN, MERGED, CLOSED) de chaque PR demandée, ou CONFLIT pour une PR ouverte
    en conflit avec sa base ; une PR illisible est omise."""
    repo = str(cfg.get("repo") or "").strip()
    out = {}
    if not repo:
        return out
    for n in numeros[:20]:
        code, txt = run(["gh", "pr", "view", str(n), "--repo", repo, "--json", "state,mergeable"], timeout=20)
        if code == 0:
            try:
                x = json.loads(txt)
                out[str(n)] = "CONFLIT" if x.get("state") == "OPEN" and x.get("mergeable") == "CONFLICTING" else x.get("state", "")
            except Exception:
                pass
    return out


def detail_garde(cfg, numero):
    """Les fichiers que la garde (réglage « garde ») signale sur une PR, d'après le journal de son échec :
    les lignes « ✗ <fichier> — … », comptées par fichier."""
    repo = str(cfg.get("repo") or "").strip()
    garde_nom = str(cfg.get("garde") or "").strip().lower()
    if not repo or not garde_nom or not numero:
        return {"etat": "echec", "fichiers": []}
    code, txt = run(["gh", "pr", "checks", str(numero), "--repo", repo, "--json", "name,link,state"], timeout=30)
    if code not in (0, 1, 8):
        return {"etat": "echec", "fichiers": []}
    try:
        checks = json.loads(txt or "[]")
    except Exception:
        checks = []
    lien = next((c.get("link") or "" for c in checks if garde_nom in (c.get("name") or "").lower()), "")
    m = re.search(r"/actions/runs/(\d+)", lien)
    if not m:
        return {"etat": "echec", "fichiers": []}
    _, journal = run(["gh", "run", "view", m.group(1), "--repo", repo, "--log-failed"], timeout=60)
    return {"etat": "pret", "fichiers": fichiers_garde(journal)}


def fichiers_garde(journal):
    """« ✗ chemin/du/test.tsx — test retiré : … » -> [{"fichier": "test", "changements": n}], dans l'ordre."""
    compte = {}
    for ligne in journal.splitlines():
        m = re.search(r"✗\s+(\S+)\s+—", ligne)
        if m:
            nom = os.path.basename(m.group(1))
            nom = re.sub(r"\.test\.[jt]sx?$|\.[jt]sx?$|\.py$", "", nom)
            compte[nom] = compte.get(nom, 0) + 1
    return [{"fichier": f, "changements": n} for f, n in compte.items()]


def sante(cfg):
    """L'adresse de santé réglée (« santeProd ») répond-elle ? Sans adresse réglée : `None`."""
    url = str(cfg.get("santeProd") or "").strip()
    if not url:
        return None
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return {"ok": 200 <= r.status < 300, "code": r.status}
    except urllib.error.HTTPError as e:
        return {"ok": False, "code": e.code}
    except Exception:
        return {"ok": False, "code": 0}


def systeme(cfg):
    _, txt = run(["df", "-h", "/System/Volumes/Data"])
    libre = ""
    lines = txt.splitlines()
    if len(lines) > 1:
        cols = lines[1].split()
        if len(cols) >= 5:
            taille = cols[3].replace("Gi", " Go").replace("Mi", " Mo").replace("Ti", " To")
            libre = f"{taille} libres ({cols[4].replace('%', ' %')})"
    # Le nombre de worktrees du dépôt local réglé (« depot ») ; sans réglage, rien.
    depot = str(cfg.get("depot") or "").strip()
    n = None
    if depot:
        _, wt = run(["git", "-C", os.path.expanduser(depot), "worktree", "list", "--porcelain"])
        n = sum(1 for l in wt.splitlines() if l.startswith("worktree "))
    return {"disque": libre, "worktrees": n}


def main():
    cfg_path, cli_id = sys.argv[1], sys.argv[2]
    flags = set(sys.argv[3:])
    if "--garde-detail" in flags:
        # Ce que la garde reproche à une PR : {"etat": "pret", "fichiers": [{"fichier": …, "changements": 8}]}.
        try:
            cfg = json.load(open(cfg_path))
        except Exception:
            cfg = {}
        n = next((a for a in sys.argv[3:] if a.isdigit()), "")
        print(json.dumps(detail_garde(cfg, n), ensure_ascii=False))
        return
    if "--etat" in flags:
        # L'état actuel de quelques PR, relu juste avant un merge : {"1621": "MERGED", …}.
        try:
            cfg = json.load(open(cfg_path))
        except Exception:
            cfg = {}
        print(json.dumps(etats_pr(cfg, [a for a in sys.argv[3:] if a.isdigit()])))
        return
    try:
        cfg = json.load(open(cfg_path))
        cfg_err = None
    except FileNotFoundError:
        cfg, cfg_err = {}, None
    except Exception as e:
        cfg, cfg_err = {}, f"config illisible : {e.__class__.__name__}"
    try:
        jours = float(cfg.get("joursAncien", 3))
    except Exception:
        jours = 3
    regler_fuseau(cfg.get("fuseau"))
    suivre = cfg.get("suivre") or []
    try:
        vus = json.load(open(os.path.join(os.path.dirname(cfg_path), "vus.json")))
    except Exception:
        vus = {}
    dossier_pn = dossier_plannotator(cfg)
    ouvertes = revues(dossier_pn, os.path.dirname(cfg_path))
    # « priorites.json », à côté des réglages : facultatif.
    prio = lire_priorites(os.path.dirname(cfg_path))
    mots = prio["mots"] if prio and "erreur" not in prio else []
    sess, me = sessions(cli_id, suivre if isinstance(suivre, list) else [suivre], vus if isinstance(vus, dict) else {},
                        cfg.get("epingles") if isinstance(cfg.get("epingles"), list) else [], ouvertes, mots_accord(cfg),
                        bool(dossier_pn), mots)
    piles, autres = localhost(cfg, ports_ecoute())
    data = {"sessions": sess, "moi": me, "piles": piles, "autresPiles": autres,
            "systeme": systeme(cfg), "configErreur": cfg_err, "heure": time.strftime("%H:%M:%S"),
            "sombre": theme_sombre(), "essai": essai_actif(cfg), "qct": chemin_qct(cfg),
            "aFaire": a_faire(os.path.dirname(cfg_path)),
            # Les revues ouvertes que la ligne d'aucune session ne montre.
            "revues": revues_sans_ligne(ouvertes, sess),
            "sansRepo": not str(cfg.get("repo") or "").strip(),
            "labelOk": str(cfg.get("labelOk") or "").strip(),
            "avecGarde": bool(str(cfg.get("garde") or "").strip()),
            "avecProd": bool(str(cfg.get("brancheProd") or "").strip())}
    if "--prs" in flags:
        data["prs"] = prs(cfg, jours)
        # GitHub fait foi : une PR que la liste ne montre plus (mergée, fermée) n'est plus « ouverte ».
        if data["prs"] is not None:
            listees = {p["numero"] for p in data["prs"]}
            for x in sess:
                x["prsOuvertes"] = [n for n in x.get("prsOuvertes") or [] if n in listees]
        titres = {}
        data["auteurs"] = auteurs_des_pr(titres)
        marquer_prs(data["prs"], data["auteurs"], titres, mots)
        data["orphelines"] = orphelines(piles, branches_fermees(cfg))
    if "--sante" in flags:
        data["sante"] = sante(cfg)
    prio_sortie = priorites_sortie(prio, str(cfg.get("repo") or "").strip(), "--prs" in flags)
    if prio_sortie is not None:
        data["priorites"] = prio_sortie
    print(json.dumps(data, ensure_ascii=False))


if __name__ == "__main__":
    main()
