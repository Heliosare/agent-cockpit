"""Règles de classement du collecteur. Lancer : python3 tests/test_collect.py"""
import importlib.util
import json
import os
import unittest

ICI = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("collect", os.path.join(ICI, "..", "scripts", "collect.py"))
collect = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collect)

NOW = 1_800_000_000_000
HEURE = 3_600_000


def session(cat, age_ms, prs=(), frais=True, **plus):
    d = {
        "sessionId": "local_x",
        "title": "Une session",
        "lastActivityAt": NOW - age_ms,
        "lastTurnEdgeAt": NOW - age_ms,
        "postTurnSummary": {"status_category": cat, "needs_action": "entre le code 123456 dans Chrome", "status_detail": "x"},
        "postTurnSummaryFor": "u1",
        "lastAssistantUuid": "u1" if frais else "u2",
        "prs": list(prs),
    }
    d.update(plus)
    return d


def pr(state, own=True, prNumber=1):
    p = {"prNumber": prNumber, "state": state, "url": "https://example.invalid/1"}
    if own:
        p["own"] = True
    return p


class Classement(unittest.TestCase):
    def etat(self, d):
        return collect.classer_session(d, NOW)

    def test_question_en_attente(self):
        s = self.etat(session("blocked", HEURE))
        self.assertEqual(s["etat"], "attend toi")

    def test_ses_pr_sont_mergees_la_session_est_finie(self):
        s = self.etat(session("blocked", 5 * collect.JOUR, [pr("MERGED"), pr("MERGED"), pr("CLOSED")]))
        self.assertEqual(s["etat"], "fini")

    def test_ses_pr_sont_mergees_mais_elle_vient_de_poser_une_autre_question(self):
        s = self.etat(session("blocked", HEURE, [pr("MERGED")]))
        self.assertEqual(s["etat"], "attend toi")
        d = session("blocked", HEURE, [pr("MERGED")])
        d["postTurnSummary"]["needs_action"] = "Je merge #1 ?"
        self.assertEqual(self.etat(d)["etat"], "fini")

    def test_une_pr_encore_ouverte_la_garde_active(self):
        s = self.etat(session("blocked", HEURE, [pr("MERGED"), pr("OPEN")]))
        self.assertEqual(s["etat"], "attend toi")

    def test_les_pr_seulement_citees_ne_comptent_pas(self):
        s = self.etat(session("review_ready", HEURE, [pr("MERGED", own=False), pr("MERGED", own=False)]))
        self.assertEqual(s["etat"], "à relire")

    def test_une_session_qui_travaille_reste_en_cours(self):
        d = session("blocked", 1000, [pr("MERGED")])
        d["lastTurnEdgeAt"] = NOW - 60_000
        self.assertEqual(self.etat(d)["etat"], "travaille")

    def test_une_demande_meme_vieille_t_attend_toujours(self):
        s = self.etat(session("blocked", 9 * collect.JOUR))
        self.assertEqual(s["etat"], "attend toi")
        self.assertNotIn("ancien", s)

    def test_resume_perime_ne_dit_plus_rien(self):
        s = self.etat(session("blocked", HEURE, frais=False))
        self.assertEqual(s["etat"], "inactif")
        self.assertEqual(s["detail"], "")

    def test_pas_de_code_dans_le_detail(self):
        s = self.etat(session("blocked", HEURE))
        self.assertNotIn("123456", s["detail"])

    def test_date_dans_le_fuseau_regle(self):
        # 2026-11-17 14:34:56 UTC = 15:34 à Paris, 09:34 à New York
        collect.regler_fuseau("Europe/Paris")
        self.assertEqual(collect.date_courte(1794926096000), "17/11 15:34")
        collect.regler_fuseau("America/New_York")
        self.assertEqual(collect.date_courte(1794926096000), "17/11 09:34")
        self.assertEqual(collect.date_courte(0), "")
        # Un fuseau inconnu ou absent : celui de la machine, sans erreur.
        collect.regler_fuseau("Nulle/Part")
        self.assertRegex(collect.date_courte(1794926096000), r"^\d\d/\d\d \d\d:\d\d$")
        collect.regler_fuseau(None)

    def test_rien_de_personnel_par_defaut(self):
        # Sans réglage : pas de dépôt, pas d'adresse de santé, pas de worktrees comptés.
        self.assertEqual(collect.prs({}), [])
        self.assertIsNone(collect.sante({}))
        self.assertIsNone(collect.systeme({})["worktrees"])

    def test_banc_d_essai_borne_dans_le_temps(self):
        self.assertTrue(collect.essai_actif({"essai": True, "essaiJusqua": NOW + 1000}, NOW))
        self.assertFalse(collect.essai_actif({"essai": True, "essaiJusqua": NOW - 1}, NOW))
        self.assertFalse(collect.essai_actif({"essai": True}, NOW))
        self.assertFalse(collect.essai_actif({"essaiJusqua": NOW + 1000}, NOW))

    def test_identifiant_claude_pour_qct(self):
        s = self.etat(session("completed", HEURE, cliSessionId="abc-123"))
        self.assertEqual(s["cli"], "abc-123")
        self.assertEqual(self.etat(session("completed", HEURE))["cli"], "")

    def test_qct_seulement_s_il_est_installe(self):
        import stat, tempfile
        with tempfile.TemporaryDirectory() as d:
            chemin = os.path.join(d, "qct")
            open(chemin, "w").write("#!/bin/sh\n")
            self.assertIsNone(collect.chemin_qct({"qct": chemin}))  # pas exécutable
            os.chmod(chemin, os.stat(chemin).st_mode | stat.S_IXUSR)
            self.assertEqual(collect.chemin_qct({"qct": chemin}), chemin)
            self.assertIsNone(collect.chemin_qct({"qct": False}))
            self.assertIsNone(collect.chemin_qct({"qct": os.path.join(d, "absent")}))

    def test_anciennete(self):
        self.assertTrue(collect.est_ancien(NOW - 4 * collect.JOUR, NOW, 3))
        self.assertFalse(collect.est_ancien(NOW - 2 * collect.JOUR, NOW, 3))
        self.assertFalse(collect.est_ancien(0, NOW, 3))

    def test_piles_orphelines(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            entrees = [
                {"name": "garde", "runtimeArgs": ["--dir", d]},
                {"name": "disparue", "runtimeArgs": ["-c", "cd /nulle/part/apps/web && npm run dev"]},
                {"name": "epinglee", "runtimeArgs": ["--dir", "/nulle/part"]},
                {"name": "arretee", "runtimeArgs": ["--dir", "/nulle/part"]},
            ]
            piles = [
                {"nom": "garde", "lanceur": "garde", "port": 1, "actif": True, "epinglee": False},
                {"nom": "disparue", "lanceur": "disparue", "port": 2, "actif": True, "epinglee": False},
                {"nom": "epinglee", "lanceur": "epinglee", "port": 3, "actif": True, "epinglee": True},
                {"nom": "arretee", "lanceur": "arretee", "port": 4, "actif": False, "epinglee": False},
            ]
            # Un dossier qui n'est pas un dépôt git, sans PR fermée connue : gardé.
            self.assertEqual(collect.orphelines(piles, set(), entrees), [2])
            self.assertEqual(collect.dossier_entree(entrees[1]), "/nulle/part/apps/web")
            # Un chemin avec des espaces reste entier.
            self.assertEqual(collect.dossier_entree({"runtimeArgs": ["--dir", "/a b/c d"]}), "/a b/c d")

    def test_groupe_et_role_d_une_pile(self):
        self.assertEqual(collect.role_et_groupe("test-essai-api"), ("api", "test-essai"))
        self.assertEqual(collect.role_et_groupe("web-integration-12"), ("web", "integration-12"))
        self.assertEqual(collect.role_et_groupe("capture-static"), ("", "capture-static"))
        self.assertEqual(collect.role_et_groupe("api-dev-main-3211", 3211), ("api", "dev-main"))

    def test_fichiers_signales_par_la_garde(self):
        journal = "\n".join([
            "guard\tstep\t2026-11-17T20:33:42Z ✗ apps/web/src/__tests__/a/decision-x.test.tsx — test retiré : it(\"…\")",
            "guard\tstep\t2026-11-17T20:33:42Z ✗ apps/web/src/__tests__/a/decision-x.test.tsx — expect retiré ou modifié : …",
            "guard\tstep\t2026-11-17T20:33:42Z ✗ tests/autre.py — test retiré : …",
            "guard\tstep\t2026-11-17T20:33:42Z 2 changement(s) …",
        ])
        self.assertEqual(collect.fichiers_garde(journal), [{"fichier": "decision-x", "changements": 2}, {"fichier": "autre", "changements": 1}])
        self.assertEqual(collect.detail_garde({}, "12"), {"etat": "echec", "fichiers": []})

    def test_un_tour_en_cours_se_voit_dans_la_transcription(self):
        import tempfile, time as t
        maintenant = t.time() * 1000
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "cli.jsonl")
            def ecrire(*entrees):
                open(chemin, "w").write("\n".join(json.dumps(e) for e in entrees) + "\n")
            d = session("review_ready", 60_000, cliSessionId="cli", frais=False)
            d["lastTurnEdgeAt"] = d["lastActivityAt"]
            trouve = lambda cli: [chemin]
            # Un outil lancé, sans réponse encore : la session travaille.
            ecrire({"type": "user", "message": {"content": "vas-y"}},
                   {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [{"type": "tool_use"}]}},
                   {"type": "custom-title"})
            self.assertEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")
            # Le tour est fini : elle ne travaille plus.
            ecrire({"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text"}]}})
            self.assertNotEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")
            # Tour fini, mais un sous-agent lancé en fond n'a pas encore rendu : elle travaille.
            iso = t.strftime("%Y-%m-%dT%H:%M:%SZ", t.gmtime())
            lance = {"type": "assistant", "timestamp": iso, "message": {"stop_reason": "tool_use", "content": [
                {"type": "tool_use", "id": "t1", "name": "Agent", "input": {"run_in_background": "true"}}]}}
            fin = {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text"}]}}
            ecrire(lance, fin)
            self.assertEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")
            # Sa notification de fin est arrivée : plus rien en cours.
            ecrire(lance, {"type": "user", "message": {"content": "<task-notification><tool-use-id>t1</tool-use-id><status>completed</status></task-notification>"}}, fin)
            self.assertNotEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")
            # Une commande de fond refusée n'a jamais tourné.
            ecrire({"type": "assistant", "timestamp": iso, "message": {"stop_reason": "tool_use", "content": [
                {"type": "tool_use", "id": "t2", "name": "Bash", "input": {"run_in_background": True}}]}},
                   {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t2", "is_error": True}]}}, fin)
            self.assertNotEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")
            # Tour fini, mais un sous-agent écrit encore sa transcription : elle travaille.
            ecrire(fin)
            os.makedirs(os.path.join(dossier, "cli", "subagents"))
            sous = os.path.join(dossier, "cli", "subagents", "agent-1.jsonl")
            open(sous, "w").write("{}\n")
            r = collect.classer_session(d, maintenant, trouve)
            self.assertEqual(r["etat"], "travaille")
            self.assertIn("sous-agent", r["raison"])
            # Il s'est tu depuis dix minutes : plus rien.
            os.utime(sous, (maintenant / 1000 - 600, maintenant / 1000 - 600))
            self.assertNotEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")
            # Un tour interrompu ne compte pas.
            ecrire({"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}})
            self.assertNotEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")

    def test_titres_suivis(self):
        self.assertTrue(collect.est_suivie("MVP : étape 4", ["mvp"]))
        self.assertFalse(collect.est_suivie("Le MVP", ["MVP"]))
        self.assertFalse(collect.est_suivie("MVP", []))

    def test_pr_mergees_mais_derniere_question_sans_reponse(self):
        import tempfile, time as t
        maintenant = t.time() * 1000
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "cli.jsonl")
            def ecrire(*entrees):
                open(chemin, "w").write("\n".join(json.dumps(e) for e in entrees) + "\n")
                os.utime(chemin, (maintenant / 1000 - 3600, maintenant / 1000 - 3600))
            trouve = lambda cli: [chemin]
            # Résumé de l'app plus à jour, PR toutes mergées, dernier tour fini sur une demande d'accord.
            d = session("completed", 3_600_000, [pr("MERGED"), pr("MERGED")], frais=False, cliSessionId="cli")
            d["lastActivityAt"] = d["lastTurnEdgeAt"] = maintenant - 3_600_000
            demande = {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
                {"type": "tool_use", "id": "w", "name": "mcp__x__wrap_up", "input": {"recap": "…", "ask": "J'applique les étapes sur le serveur ?", "blocked": True,
                                                                                   "actions": [{"label": "Oui, applique"}, {"label": "Pas maintenant"}]}}]}}
            retour = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "w"}]}}
            fin = {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "…"}]}}
            ecrire(demande, retour, fin)
            r = collect.classer_session(d, maintenant, trouve)
            self.assertEqual(r["etat"], "attend toi")
            self.assertEqual(r["detail"], "J'applique les étapes sur le serveur ?")
            # Sa recommandation : le premier bouton qu'elle proposait.
            self.assertEqual(r["reco"], "Oui, applique")
            # Un tour fini sans question : la règle « livrée » reprend.
            ecrire({"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
                {"type": "tool_use", "id": "w", "name": "mcp__x__wrap_up", "input": {"recap": "fini"}}]}}, retour, fin)
            self.assertEqual(collect.classer_session(d, maintenant, trouve)["etat"], "fini")
            # La personne a répondu depuis : elle n'attend plus.
            ecrire(demande, retour, fin, {"type": "user", "message": {"content": "OK, applique"}})
            self.assertNotEqual(collect.classer_session(d, maintenant, trouve)["etat"], "attend toi")
            # Une question vieille de plus de trois jours, PR mergées : c'est du passé.
            ecrire(demande, retour, fin)
            d["lastActivityAt"] = d["lastTurnEdgeAt"] = maintenant - 4 * collect.JOUR
            self.assertEqual(collect.classer_session(d, maintenant, trouve)["etat"], "fini")

    def test_seul_un_message_de_la_personne_efface_une_question(self):
        import tempfile, time as t
        maintenant = t.time() * 1000
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "cli.jsonl")
            def ecrire(*entrees):
                open(chemin, "w").write("\n".join(json.dumps(e) for e in entrees) + "\n")
                os.utime(chemin, (maintenant / 1000 - 3600, maintenant / 1000 - 3600))
            trouve = lambda cli: [chemin]
            d = session("completed", 3_600_000, [pr("MERGED")], frais=False, cliSessionId="cli")
            d["lastActivityAt"] = d["lastTurnEdgeAt"] = maintenant - 3_600_000
            demande = {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
                {"type": "tool_use", "id": "w", "name": "mcp__x__wrap_up", "input": {"recap": "…", "ask": "Option A ou B ?"}}]}}
            fin = {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "…"}]}}
            def recu(texte, origine=None, meta=False):
                x = {"type": "user", "message": {"content": [{"type": "text", "text": texte}]}}
                if origine:
                    x["origin"] = {"kind": origine}
                if meta:
                    x["isMeta"] = True
                return x
            pas_elle = [
                recu("Another Claude session sent a message: pour info", "peer", True),
                recu("<task-notification><task-id>t</task-id></task-notification>", "task-notification"),
                recu("<system-reminder>The session « x » you started ended its turn</system-reminder>"),
                recu("<system-reminder>note</system-reminder>", "human"),
                recu("Base directory for this skill: /x", None, True),
            ]
            for x in pas_elle:
                ecrire(demande, fin, x, fin)
                r = collect.classer_session(d, maintenant, trouve)
                self.assertEqual((r["etat"], r["detail"]), ("attend toi", "Option A ou B ?"), x)
            # Elle a répondu : tapé, pressé un bouton du panneau, ou écrit sans que l'app dise d'où.
            for x in (recu("B", "human"), recu("The plugin sent: B", "plugin"), recu("B")):
                ecrire(demande, fin, x, fin)
                self.assertNotEqual(collect.classer_session(d, maintenant, trouve)["etat"], "attend toi", x)

    def test_une_question_perimee_disparait(self):
        import tempfile, time as t
        maintenant = t.time() * 1000
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "cli.jsonl")
            def ecrire(*entrees):
                open(chemin, "w").write("\n".join(json.dumps(e) for e in entrees) + "\n")
                os.utime(chemin, (maintenant / 1000 - 3600, maintenant / 1000 - 3600))
            trouve = lambda cli: [chemin]
            def demande(ask):
                return {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
                    {"type": "tool_use", "id": "w", "name": "mcp__x__wrap_up", "input": {"recap": "…", "ask": ask}}]}}
            retour = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "w"}]}}
            fin = {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "…"}]}}
            pair = {"type": "user", "isMeta": True, "origin": {"kind": "peer"}, "message": {"content": [{"type": "text", "text": "Another Claude session sent a message: Oui"}]}}
            def cas(cat, prs, frais=True):
                d = session(cat, 3_600_000, prs, frais=frais, cliSessionId="cli")
                d["lastActivityAt"] = d["lastTurnEdgeAt"] = maintenant - 3_600_000
                return collect.classer_session(d, maintenant, trouve)["etat"]
            # Sa PR est mergée, et la question ne citait qu'elle (pas seulement pour un merge) : réglée.
            ecrire(demande("Tu poses l'étiquette d'accord sur la PR #7 ?"), retour, fin)
            self.assertEqual(cas("blocked", [pr("MERGED", prNumber=7)]), "fini")
            # Tant que la PR est ouverte, ou si la question cite autre chose, elle attend.
            self.assertEqual(cas("blocked", [pr("OPEN", prNumber=7)]), "attend toi")
            ecrire(demande("Pour #7 c'est fait ; je lance #9 ?"), retour, fin)
            self.assertEqual(cas("blocked", [pr("MERGED", prNumber=7)]), "attend toi")
            # Elle parle d'un merge sans citer de PR, et tout est mergé : réglée.
            ecrire(demande("Redémarrer tout de suite, ou attendre le merge du correctif ?"), retour, fin)
            self.assertEqual(cas("blocked", [pr("MERGED", prNumber=7)]), "fini")
            # Elle a reparlé depuis sa question, après un message d'une autre session, et l'app
            # dit qu'elle a terminé : la vieille question ne revient pas.
            ecrire(demande("Option A ou B ?"), retour, fin, pair, fin)
            self.assertNotEqual(cas("completed", []), "attend toi")
            # L'app dit qu'elle attend toujours, ou son résumé n'est plus à jour : la question reste.
            self.assertEqual(cas("blocked", []), "attend toi")
            self.assertEqual(cas("completed", [], frais=False), "attend toi")
            # Le texte de fin du même tour que la question n'est pas « reparler ».
            ecrire(demande("Option A ou B ?"), retour, fin)
            self.assertEqual(cas("completed", []), "attend toi")

    def test_pr_mergees_et_question_qui_ne_porte_pas_sur_leur_merge(self):
        siennes = [{"prNumber": 7}]
        self.assertTrue(collect.question_encore_ouverte({"needs_action": "choisir A ou B pour l'étape 3"}, siennes))
        self.assertTrue(collect.question_encore_ouverte({"needs_action": "Je merge #9 ?"}, siennes))
        self.assertFalse(collect.question_encore_ouverte({"needs_action": "Je merge #7 ?"}, siennes))
        self.assertFalse(collect.question_encore_ouverte({"status_detail": "en attente du merge"}, siennes))

    def test_des_taches_de_fond_ne_cachent_pas_une_question(self):
        import tempfile, time as t
        maintenant = t.time() * 1000
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "cli.jsonl")
            demande = {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
                {"type": "tool_use", "id": "w", "name": "mcp__x__wrap_up", "input": {"recap": "…", "ask": "Option A ou B ?", "blocked": True}}]}}
            fin = {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "…"}]}}
            open(chemin, "w").write(json.dumps(demande) + "\n" + json.dumps(fin) + "\n")
            trouve = lambda cli: [chemin]
            d = session("completed", 600_000, [pr("MERGED")], frais=False, cliSessionId="cli")
            d["lastActivityAt"] = d["lastTurnEdgeAt"] = maintenant - 600_000
            vraies = collect.taches_de_fond
            collect.taches_de_fond = lambda chemin, now: 3
            try:
                r = collect.classer_session(d, maintenant, trouve)
                self.assertEqual((r["etat"], r["detail"]), ("attend toi", "Option A ou B ?"))
                # Sans question, des tâches de fond : elle travaille.
                open(chemin, "w").write(json.dumps(fin) + "\n")
                self.assertEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")
                # Un message pas encore traité après la question : son tour à elle a repris.
                recu = {"type": "user", "origin": {"kind": "peer"}, "message": {"content": [{"type": "text", "text": "Another Claude session sent a message: fais X"}]}}
                open(chemin, "w").write("\n".join(json.dumps(e) for e in (demande, fin, recu)) + "\n")
                self.assertEqual(collect.classer_session(d, maintenant, trouve)["etat"], "travaille")
            finally:
                collect.taches_de_fond = vraies

    def test_accord_demande_par_le_texte_d_une_pr(self):
        oui = [
            "## Mon-accord\nRequis : nouveau test verrouillé.\n\n## Besoin\nx",
            "## mon accord\n\n**Requis** (un test change)",
            "- La garde reste rouge tant que la personne n'a pas posé `mon-accord`.",
        ]
        non = [
            "## Mon-accord\nNon requis : aucun test verrouillé n'est modifié.\n\n## Besoin\nmon-accord en attente ailleurs",
            "## Besoin\nRequis pour la suite.",
            "Le label mon-accord est déjà posé, on attend la CI.",
            "",
        ]
        for corps in oui:
            self.assertTrue(collect.accord_demande(corps, "mon-accord"), corps)
        for corps in non:
            self.assertFalse(collect.accord_demande(corps, "mon-accord"), corps)
        self.assertFalse(collect.accord_demande(oui[0], ""))

    def test_pr_dont_l_accord_est_a_poser(self):
        def une(numero, corps, labels=(), garde="SUCCESS", brouillon=False):
            return {"number": numero, "title": "t", "url": "u", "labels": [{"name": l} for l in labels], "isDraft": brouillon,
                    "statusCheckRollup": [{"name": "Ma garde", "status": "COMPLETED", "conclusion": garde}],
                    "baseRefName": "dev", "headRefName": "b", "updatedAt": "2026-01-01T10:00:00Z", "mergeable": "MERGEABLE", "body": corps}
        liste = [
            une(1, "## Mon-accord\nRequis : test ajouté."),
            une(2, "## Mon-accord\nNon requis."),
            une(3, "## Mon-accord\nRequis.", labels=["mon-accord"]),
            une(4, "rien", garde="FAILURE"),
            une(5, "## Mon-accord\nRequis.", brouillon=True),
        ]
        vrai = collect.run
        collect.run = lambda argv, timeout=20, cwd=None: (0, json.dumps(liste))
        try:
            avec = {p["numero"]: p["okRequis"] for p in collect.prs({"repo": "moi/depot", "garde": "garde", "labelOk": "mon-accord"})}
            sans = {p["numero"]: p["okRequis"] for p in collect.prs({"repo": "moi/depot", "garde": "garde"})}
        finally:
            collect.run = vrai
        self.assertEqual(avec, {1: True, 2: False, 3: False, 4: True, 5: False})
        # Sans label réglé, rien n'est demandé.
        self.assertEqual(set(sans.values()), {False})

    def test_ses_pr_encore_ouvertes(self):
        d = session("completed", HEURE, [pr("OPEN"), pr("MERGED")])
        self.assertEqual(collect.classer_session(d, NOW)["prsOuvertes"], [1])
        self.assertFalse(collect.classer_session(d, NOW)["livree"])
        self.assertTrue(collect.classer_session(session("completed", HEURE, [pr("MERGED")]), NOW)["livree"])
        self.assertEqual(collect.classer_session(session("completed", HEURE, [pr("OPEN", own=False)]), NOW)["prsOuvertes"], [])

    def test_revues_plannotator_ouvertes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as dossier:
            self.assertEqual(collect.revues(dossier), [])
            os.makedirs(os.path.join(dossier, "sessions"))
            def revue(pid, **plus):
                json.dump({"pid": pid, "port": 5000 + pid, "url": f"http://localhost:{5000 + pid}", "mode": "review",
                           "target": "/Users/moi/projet/mon-worktree/", "hostSession": "claude-code:cli-x", **plus},
                          open(os.path.join(dossier, "sessions", f"{pid}.json"), "w"))
            revue(1)
            revue(2, mode="plan")
            revue(3)  # son processus ne tourne plus : la revue est fermée
            app = lambda: {"cli-x": {"sessionId": "local_x", "title": "Ma session"}}
            r = collect.revues(dossier, dossier, en_vie=lambda pid: pid != 3, message=lambda cli, port=0: "Le plan tient en trois étapes.", connues=app)
            self.assertEqual((r[0]["session"], r[0]["sessionId"]), ("Ma session", "local_x"))
            self.assertEqual([(x["port"], x["type"]) for x in r], [(5001, "Relecture avant commit"), (5002, "Plan à valider")])
            self.assertEqual(r[0]["cible"], "mon-worktree")
            self.assertEqual(r[0]["phrase"], "Le plan tient en trois étapes.")
            # Un document relu dit lui-même ce qu'il décide : son titre passe avant le dernier message.
            doc = os.path.join(dossier, "plan.md")
            open(doc, "w").write("\n# Refonte du formulaire\n\nTexte.\n")
            revue(4, mode="annotate", target=doc)
            r = collect.revues(dossier, dossier, en_vie=lambda pid: pid == 4, message=lambda cli, port=0: "Autre chose.", connues=app)
            self.assertEqual((r[0]["type"], r[0]["phrase"], r[0]["cible"]), ("Document à annoter", "Refonte du formulaire", "plan.md"))
            # Un résumé express plus ancien que la revue n'est jamais repris.
            json.dump({"local_x": {"etat": "pret", "texte": "📌 Vieux résumé"}}, open(os.path.join(dossier, "resumes.json"), "w"))
            r = collect.revues(dossier, dossier, en_vie=lambda pid: pid == 1, message=lambda cli, port=0: "Fusion faite, un seul conflit.", connues=app)
            self.assertEqual(r[0]["phrase"], "Fusion faite, un seul conflit.")
            # Sans message lisible : ce qui est relu.
            self.assertEqual(collect.revues(dossier, dossier, en_vie=lambda pid: pid == 1, message=lambda cli, port=0: "", connues=app)[0]["phrase"], "mon-worktree")

    def test_message_qui_parle_de_la_revue(self):
        textes = ["Les tests tournent encore.", "J'attends ton Approve.", "La revue est ouverte sur http://localhost:5123 : fusion faite.", "Vieux message."]
        self.assertTrue(collect.choisir_message(textes, 5123).startswith("La revue est ouverte"))
        self.assertEqual(collect.choisir_message(textes, 9999), "J'attends ton Approve.")
        self.assertEqual(collect.choisir_message(["Rien à voir.", "Avant."]), "Rien à voir.")
        self.assertEqual(collect.choisir_message([]), "")

    def test_phrase_courte(self):
        self.assertEqual(collect.phrase_courte("## Titre : la PR #12 et mon_fichier"), "Titre : la PR #12 et mon_fichier")
        self.assertEqual(collect.phrase_courte("**Fusion** faite : `un` seul conflit."), "Fusion faite : un seul conflit.")
        longue = "Première phrase assez longue pour compter. " * 5 + "Suite " * 80
        self.assertTrue(collect.phrase_courte(longue).endswith("compter."))
        self.assertTrue(collect.phrase_courte("mot " * 200).endswith("…"))
        self.assertLessEqual(len(collect.phrase_courte("mot " * 200)), 301)

    def test_dossier_plannotator(self):
        self.assertEqual(collect.dossier_plannotator({"plannotator": False}, {}), "")
        self.assertEqual(collect.dossier_plannotator({"plannotator": "/ailleurs/pn"}, {}), "/ailleurs/pn")
        self.assertEqual(collect.dossier_plannotator({}, {"PLANNOTATOR_DATA_DIR": "/donnees/pn"}), "/donnees/pn")

    def test_liste_a_faire(self):
        import tempfile
        with tempfile.TemporaryDirectory() as dossier:
            self.assertEqual(collect.a_faire(dossier), [])
            json.dump([{"id": "t1", "texte": " Relancer le test ", "pour": "2030-01-02", "session": "local_x"}, {"texte": ""}, "bruit"],
                      open(os.path.join(dossier, "a-faire.json"), "w"))
            self.assertEqual(collect.a_faire(dossier), [
                {"id": "t1", "texte": "Relancer le test", "detail": "", "pour": "2030-01-02", "session": "local_x"}])

    def test_vue_ou_non_depuis_son_dernier_tour(self):
        d = session("completed", HEURE)
        self.assertFalse(self.etat(d)["vu"])  # jamais ouverte
        d["lastFocusedAt"] = d["lastTurnEdgeAt"] - 1000
        self.assertFalse(self.etat(d)["vu"])  # ouverte avant la fin de son tour
        d["lastFocusedAt"] = d["lastTurnEdgeAt"] + 1000
        self.assertTrue(self.etat(d)["vu"])
        self.assertTrue(self.etat(session("completed", HEURE, isArchived=True))["vu"])  # archivée : jamais « à vérifier »

    def test_marquee_vue_depuis_le_panneau(self):
        import tempfile, time as t
        maintenant = int(t.time() * 1000)
        with tempfile.TemporaryDirectory() as dossier:
            os.makedirs(os.path.join(dossier, "a", "b"))
            def poser(nom, cat, **plus):
                d = session(cat, HEURE, sessionId=nom, **plus)
                d["lastActivityAt"] = d["lastTurnEdgeAt"] = maintenant - HEURE
                if cat == "completed":
                    d["postTurnSummary"]["needs_action"] = ""
                json.dump(d, open(os.path.join(dossier, "a", "b", f"{nom}.json"), "w"))
            poser("local_fini", "completed")
            poser("local_relire", "review_ready")
            ancien, collect.SESSIONS = collect.SESSIONS, dossier
            try:
                etats = lambda vus: {s["id"]: (s["etat"], s["vu"]) for s in collect.sessions("moi", (), vus)[0]}
                self.assertEqual(etats({}), {"local_fini": ("fini", False), "local_relire": ("à relire", False)})
                vus = {"local_fini": maintenant - HEURE, "local_relire": maintenant - HEURE}
                self.assertEqual(etats(vus), {"local_fini": ("fini", True), "local_relire": ("fini", True)})
                # La session a bougé depuis le clic : la marque ne vaut plus.
                self.assertEqual(etats({"local_fini": maintenant - 2 * HEURE})["local_fini"], ("fini", False))
            finally:
                collect.SESSIONS = ancien

    def test_surnom_d_une_session_epinglee(self):
        epingles = [{"titre": "chef", "nom": "Coordinateur"}]
        self.assertEqual(collect.surnom_epingle("Chef d'orchestre", epingles), "Coordinateur")
        self.assertEqual(collect.surnom_epingle("Autre", epingles), "")
        self.assertEqual(collect.surnom_epingle("Chef", None), "")


if __name__ == "__main__":
    unittest.main()
