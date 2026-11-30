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
        # Sans question lue dans sa conversation, celle affichée est celle du résumé de l'app.
        self.assertFalse(s["posee"])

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
            # La question affichée est bien celle qu'elle a posée.
            self.assertTrue(r["posee"])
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
            r = collect.revues(dossier, dossier, en_vie=lambda pid: pid != 3, connues=app)
            self.assertEqual((r[0]["session"], r[0]["sessionId"], r[0]["cli"]), ("Ma session", "local_x", "cli-x"))
            self.assertEqual([(x["port"], x["type"]) for x in r], [(5001, "Relecture avant commit"), (5002, "Plan à valider")])
            # Un dossier relu n'a pas de titre : son nom suffit.
            self.assertEqual((r[0]["titre"], r[0]["cible"]), ("", "mon-worktree"))
            self.assertNotIn("phrase", r[0])
            # Un document relu dit lui-même ce qu'il décide : son premier titre.
            doc = os.path.join(dossier, "plan.md")
            open(doc, "w").write("\n# Refonte du formulaire\n\nTexte.\n")
            revue(4, mode="annotate", target=doc)
            r = collect.revues(dossier, dossier, en_vie=lambda pid: pid == 4, connues=app)
            self.assertEqual((r[0]["type"], r[0]["titre"], r[0]["cible"]), ("Document à annoter", "Refonte du formulaire", "plan.md"))
            # La cible est un nom de fichier : jamais masquée, seulement coupée à 80 caractères.
            long = "plan_de_la_refonte_complete_du_formulaire_d_inscription_" * 2 + ".md"
            revue(5, mode="annotate", target=os.path.join(dossier, long))
            r = collect.revues(dossier, dossier, en_vie=lambda pid: pid == 5, connues=app)
            self.assertEqual(r[0]["cible"], long[:80])

    def test_titre_et_cible_de_ce_qui_est_relu(self):
        import tempfile
        with tempfile.TemporaryDirectory() as dossier:
            seul = os.path.join(dossier, "plan.md")
            open(seul, "w").write("# Le plan\n")
            sans = os.path.join(dossier, "notes.md")
            open(sans, "w").write("Pas de titre.\n")
            self.assertEqual(collect.titre_et_cible(seul), ("Le plan", "plan.md"))
            # Plusieurs fichiers joints par « , » : le premier titre trouvé, et le nombre des autres.
            self.assertEqual(collect.titre_et_cible(f"{sans}, {seul}"), ("Le plan", "notes.md (+1)"))
            self.assertEqual(collect.titre_et_cible(f"{seul},{sans},{dossier}"), ("Le plan", "plan.md (+2)"))
            # Un dossier : pas de titre.
            self.assertEqual(collect.titre_et_cible(dossier + "/"), ("", os.path.basename(dossier)))
            self.assertEqual(collect.titre_et_cible(""), ("", ""))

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


def iso(ms):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def lancement(ident, commande, quand, fond=True):
    entree = {"command": commande, **({"run_in_background": True} if fond else {})}
    return {"type": "assistant", "timestamp": iso(quand), "message": {"stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": ident, "name": "Bash", "input": entree}]}}


def outil(ident, nom, entree, quand):
    return {"type": "assistant", "timestamp": iso(quand), "message": {"stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": ident, "name": nom, "input": entree}]}}


def resultat(ident, texte, quand):
    return {"type": "user", "timestamp": iso(quand), "message": {"content": [{"type": "tool_result", "tool_use_id": ident, "content": texte}]}}


def sortie_de(ident):
    return f"/tmp/essai/tasks/b{ident}.output"


def accuse(ident, quand):
    return resultat(ident, f"Command running in background with ID: b{ident}. Output is being written to: {sortie_de(ident)}", quand)


def notification(ident, statut, quand):
    return {"type": "user", "timestamp": iso(quand), "origin": {"kind": "task-notification"}, "message": {"content": [
        {"type": "text", "text": f"<task-notification><task-id>b{ident}</task-id><tool-use-id>{ident}</tool-use-id><status>{statut}</status></task-notification>"}]}}


PERSONNE = {"type": "user", "message": {"content": "vas-y"}}
FIN = {"type": "assistant", "message": {"stop_reason": "end_turn", "content": [{"type": "text", "text": "…"}]}}
FERMEE = '{"decision": "dismissed"}'


def bilan(recap):
    return {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": "w", "name": "mcp__x__wrap_up", "input": {"recap": recap}}]}}


EN_PARLE = bilan("Revue Plannotator ouverte, j'attends ta décision.")


def question(ask, actions=None):
    entree = {"recap": "…", "ask": ask, **({"actions": actions} if actions is not None else {})}
    return {"type": "assistant", "message": {"stop_reason": "tool_use", "content": [
        {"type": "tool_use", "id": "w", "name": "mcp__x__wrap_up", "input": entree}]}}


class Revues(unittest.TestCase):
    def setUp(self):
        import tempfile, time as t
        self.dossier = tempfile.TemporaryDirectory()
        self.chemin = os.path.join(self.dossier.name, "cli.jsonl")
        self.maintenant = int(t.time()) * 1000
        self.trouve = lambda cli: [self.chemin]

    def tearDown(self):
        self.dossier.cleanup()

    def ecrire(self, *entrees):
        open(self.chemin, "w").write("\n".join(json.dumps(e) for e in entrees) + "\n")
        os.utime(self.chemin, (self.maintenant / 1000 - 3600, self.maintenant / 1000 - 3600))

    def revue(self, *entrees):
        self.ecrire(*entrees)
        return collect.derniere_revue({"cliSessionId": "cli"}, self.trouve)

    def classer(self, *entrees, revues=None, cat="review_ready", prs=(), resume=None):
        self.ecrire(*entrees)
        d = session(cat, HEURE, prs, frais=resume is not None, cliSessionId="cli")
        if resume is not None:
            d["postTurnSummary"]["needs_action"] = resume
        d["lastActivityAt"] = d["lastTurnEdgeAt"] = self.maintenant - HEURE
        return collect.classer_session(d, self.maintenant, self.trouve, revues=revues)

    def test_revue_fermee_sans_decision(self):
        t = self.maintenant - 2 * HEURE
        # Une revue au premier plan : son retour dit « dismissed ».
        r = self.revue(lancement("l1", "plannotator annotate /tmp/essai/plan.md --gate --json", t, fond=False),
                       resultat("l1", FERMEE, t + 60_000), FIN)
        self.assertEqual(r, {"etat": "fermee", "quand": t + 60_000, "type": "Document à annoter", "cible": "plan.md", "enParle": None})
        # En tâche de fond : fin de la tâche, puis la session lit sa sortie, qui dit « dismissed ».
        r = self.revue(lancement("l1", "cd /tmp && PORT=1 plannotator review --gate --json", t), accuse("l1", t + 1000),
                       notification("l1", "completed", t + 50_000), outil("r1", "Read", {"file_path": sortie_de("l1")}, t + 51_000),
                       resultat("r1", FERMEE, t + 52_000), FIN)
        self.assertEqual((r["etat"], r["quand"], r["type"], r["cible"]), ("fermee", t + 52_000, "Relecture avant commit", ""))

    def test_seule_la_sortie_de_la_revue_la_ferme(self):
        t = self.maintenant - 2 * HEURE
        debut = [lancement("l1", "plannotator annotate plan.md --gate --json", t), accuse("l1", t + 1000)]
        # Un résultat sans rapport (un autre fichier lu) qui contient « dismissed » ne ferme rien.
        autre = [outil("r1", "Read", {"file_path": "/tmp/autre/session.jsonl"}, t + 2000), resultat("r1", FERMEE, t + 3000), FIN]
        self.assertEqual(self.revue(*debut, *autre)["etat"], "interrompue")
        # Le même texte lu dans le fichier de sortie de la tâche la ferme, par son chemin ou par son identifiant.
        lu = [outil("r2", "Bash", {"command": f"cat {sortie_de('l1')}"}, t + 2000), resultat("r2", FERMEE, t + 3000), FIN]
        self.assertEqual(self.revue(*debut, *lu)["etat"], "fermee")
        lu = [outil("r3", "TaskOutput", {"task_id": "bl1"}, t + 2000), resultat("r3", FERMEE, t + 3000), FIN]
        self.assertEqual(self.revue(*debut, *lu)["etat"], "fermee")

    def test_revue_interrompue_ou_rendue(self):
        t = self.maintenant - 2 * HEURE
        lance = [lancement("l1", "plannotator annotate plan.md --gate", t), accuse("l1", t + 1000)]
        # Lancée en fond, rien d'autre : interrompue, à l'heure du lancement.
        r = self.revue(*lance, FIN)
        self.assertEqual((r["etat"], r["quand"]), ("interrompue", t))
        # La tâche a fini et rendu quelque chose, sans « dismissed » : plus rien en attente.
        self.assertIsNone(self.revue(*lance, notification("l1", "completed", t + 9000), FIN))
        # La tâche s'est arrêtée sans finir : interrompue.
        self.assertEqual(self.revue(*lance, notification("l1", "killed", t + 9000), FIN)["etat"], "interrompue")
        # La notification peut arriver hors d'une entrée « user » : elle compte quand même.
        file = {"type": "queue-operation", "timestamp": iso(t + 9000), "content": "<task-notification><tool-use-id>l1</tool-use-id><status>completed</status></task-notification>"}
        self.assertIsNone(self.revue(*lance, file, FIN))

    def test_decision_prise_ou_reponse_de_la_personne(self):
        t = self.maintenant - 2 * HEURE
        for decision in ('{"decision":"approved"}', '{"decision" : "annotated", "feedback": "x"}'):
            self.assertIsNone(self.revue(lancement("l1", "plannotator last", t, fond=False), resultat("l1", decision, t + 1000), FIN))
        # Un retour au premier plan sans décision lisible : plus rien en attente non plus.
        self.assertIsNone(self.revue(lancement("l1", "plannotator review", t, fond=False), resultat("l1", "ok", t + 1000), FIN))
        # Fermée, puis la personne a écrit : ce qui précède ne compte plus.
        self.assertIsNone(self.revue(lancement("l1", "plannotator review", t, fond=False), resultat("l1", FERMEE, t + 1000), FIN, PERSONNE, FIN))

    def test_une_relance_remplace_la_revue_fermee(self):
        t = self.maintenant - 2 * HEURE
        r = self.revue(lancement("l1", "plannotator review", t, fond=False), resultat("l1", FERMEE, t + 1000),
                       lancement("l2", "plannotator annotate-last --gate", t + 5000), accuse("l2", t + 6000), FIN)
        self.assertEqual((r["etat"], r["quand"], r["type"]), ("interrompue", t + 5000, "Document à annoter"))
        r = self.revue(lancement("l1", "plannotator review", t, fond=False), resultat("l1", FERMEE, t + 1000),
                       lancement("l2", "plannotator review", t + 5000, fond=False), resultat("l2", '{"decision":"approved"}', t + 6000), FIN)
        self.assertIsNone(r)

    def test_ce_qui_n_est_pas_un_lancement(self):
        t = self.maintenant - 2 * HEURE
        for commande in ("plannotator --help", "plannotator review --help", "plannotator sessions", "ls ~/.plannotator/sessions", "echo xplannotator review"):
            self.assertIsNone(self.revue(lancement("l1", commande, t, fond=False), resultat("l1", FERMEE, t + 1000), FIN), commande)

    def test_ce_que_la_session_a_dit_depuis_le_lancement(self):
        t = self.maintenant - 2 * HEURE
        ferme = [lancement("l1", "plannotator review", t, fond=False), resultat("l1", FERMEE, t + 1000)]
        self.assertIsNone(self.revue(*ferme, FIN)["enParle"])
        self.assertTrue(self.revue(*ferme, EN_PARLE, FIN)["enParle"])
        self.assertFalse(self.revue(*ferme, question("Option A ou B ?"), FIN)["enParle"])
        for texte in ("Code review faite, PR approved.", "Prête pour ta relecture.", "Je t'approuve ça ?"):
            self.assertFalse(self.revue(*ferme, bilan(texte), FIN)["enParle"], texte)
        self.assertTrue(self.revue(*ferme, bilan("Ouvre PLANNOTATOR"), FIN)["enParle"])
        # Le dernier « wrap_up » compte ; un « wrap_up » d'avant le lancement ne compte pas.
        self.assertFalse(self.revue(*ferme, EN_PARLE, bilan("Tests verts."), FIN)["enParle"])
        self.assertIsNone(self.revue(EN_PARLE, *ferme, FIN)["enParle"])

    def test_tache_de_la_revue_arretee_par_la_session(self):
        t = self.maintenant - 2 * HEURE
        lance = [lancement("l1", "plannotator review --gate", t), accuse("l1", t + 1000)]
        for nom, entree in (("TaskStop", {"task_id": "bl1"}), ("KillShell", {"shell_id": "bl1"})):
            r = self.revue(*lance, outil("k1", nom, entree, t + 5000), resultat("k1", "stopped", t + 6000),
                           question("Option A ou B ?"), FIN)
            self.assertIsNone(r, nom)
        # L'arrêt d'une autre tâche ne la ferme pas.
        r = self.revue(*lance, outil("k1", "TaskStop", {"task_id": "bautre"}, t + 5000), FIN)
        self.assertEqual(r["etat"], "interrompue")

    def test_cible_d_un_lancement(self):
        self.assertEqual(collect.lancement_revue('plannotator annotate --title "Mon titre" plan.md --gate'), ("Document à annoter", "plan.md"))
        self.assertEqual(collect.lancement_revue('plannotator annotate plan.md --title "Mon titre" --json'), ("Document à annoter", "plan.md"))
        self.assertEqual(collect.lancement_revue('plannotator annotate --result-file /tmp/r.json "/tmp/mes notes/le plan.md" && echo ok'),
                         ("Document à annoter", "le plan.md"))
        self.assertEqual(collect.lancement_revue("plannotator annotate 'plan.md"), ("Document à annoter", "'plan.md"))
        self.assertEqual(collect.lancement_revue("plannotator review --diff-type uncommitted"), ("Relecture avant commit", ""))
        self.assertIsNone(collect.lancement_revue("plannotator sessions"))

    def test_revue_fermee_sur_la_ligne_de_la_session(self):
        t = self.maintenant - 2 * HEURE
        ferme = [lancement("l1", "plannotator annotate /tmp/essai/plan.md", t, fond=False), resultat("l1", FERMEE, t + 60_000), EN_PARLE, FIN]
        s = self.classer(*ferme)
        self.assertEqual((s["etat"], s["raison"]), ("attend toi", "sa revue Plannotator s'est fermée sans décision"))
        self.assertEqual(s["revueFermee"], {"etat": "fermee", "quand": collect.date_courte(t + 60_000).replace(" ", " à "),
                                            "type": "Document à annoter", "cible": "plan.md"})
        self.assertRegex(s["revueFermee"]["quand"], r"^\d\d/\d\d à \d\d:\d\d$")
        self.assertFalse(s.get("direct"))
        # Une revue ouverte pour la session : c'est elle qui compte.
        ouverte = {"port": 5001, "url": "http://localhost:5001", "type": "Plan à valider", "titre": "Le plan", "cible": "plan.md"}
        s = self.classer(*ferme, revues=[ouverte])
        self.assertNotIn("revueFermee", s)
        # Sans dossier Plannotator lu, rien ne dit qu'une revue n'est plus ouverte : pas de marque.
        self.ecrire(*ferme)
        d = session("review_ready", HEURE, frais=False, cliSessionId="cli")
        d["lastActivityAt"] = d["lastTurnEdgeAt"] = self.maintenant - HEURE
        self.assertNotIn("revueFermee", collect.classer_session(d, self.maintenant, self.trouve, avec_revues=False))
        # Ses PR sont toutes mergées : elle est finie, sans marque.
        s = self.classer(*ferme, prs=[pr("MERGED")])
        self.assertEqual(s["etat"], "fini")
        self.assertNotIn("revueFermee", s)

    def test_marque_seulement_si_la_session_parle_de_la_revue(self):
        t = self.maintenant - 2 * HEURE
        ferme = [lancement("l1", "plannotator review", t, fond=False), resultat("l1", FERMEE, t + 1000)]
        # Un « wrap_up » sans rapport après la fermeture : pas de marque, sa vraie question garde ses réponses.
        s = self.classer(*ferme, question("Option A ou B ?", [{"label": "A"}, {"label": "B"}]), FIN)
        self.assertNotIn("revueFermee", s)
        self.assertEqual((s["etat"], s["choix"]), ("attend toi", ["A", "B"]))
        # Une relecture sur GitHub n'est pas la revue Plannotator.
        s = self.classer(*ferme, bilan("PR ouverte, prête pour ta relecture sur GitHub"), FIN)
        self.assertNotIn("revueFermee", s)
        # Un « wrap_up » qui en parle (Plannotator, ou le bouton « Approve ») : la marque.
        for texte in ("Je rouvre la revue dans Plannotator ?", "Pour valider, clique Approve."):
            s = self.classer(*ferme, question(texte), FIN)
            self.assertEqual((s["etat"], s["revueFermee"]["etat"]), ("attend toi", "fermee"), texte)
        # Aucun « wrap_up » depuis le lancement : le résumé de l'app décide.
        s = self.classer(*ferme, FIN, resume="Valide la revue dans Plannotator")
        self.assertEqual(s["revueFermee"]["etat"], "fermee")
        s = self.classer(*ferme, FIN, resume="Choisis entre A et B")
        self.assertNotIn("revueFermee", s)
        s = self.classer(*ferme, FIN, resume="conflict resolution approved")
        self.assertNotIn("revueFermee", s)
        s = self.classer(*ferme, FIN, resume="clique Approve dans l'onglet ouvert")
        self.assertEqual(s["revueFermee"]["etat"], "fermee")
        s = self.classer(*ferme, FIN)
        self.assertNotIn("revueFermee", s)

    def test_revue_interrompue_d_une_session_qui_ne_travaille_que_par_sa_tache_de_fond(self):
        t = self.maintenant - 10 * 60_000
        s = self.classer(lancement("l1", "plannotator annotate plan.md", t), accuse("l1", t + 1000), EN_PARLE, FIN)
        self.assertEqual((s["etat"], s["raison"]), ("attend toi", "sa revue Plannotator s'est arrêtée sans décision"))
        self.assertEqual(s["revueFermee"]["etat"], "interrompue")
        # Lancée il y a moins d'une minute : Plannotator n'a peut-être pas encore écrit sa revue.
        t = self.maintenant - 20_000
        s = self.classer(lancement("l1", "plannotator annotate plan.md", t), accuse("l1", t + 1000), EN_PARLE, FIN)
        self.assertNotIn("revueFermee", s)
        self.assertEqual(s["etat"], "travaille")

    def test_revue_ouverte_meme_si_elle_parait_travailler(self):
        d = session("completed", 1000, cliSessionId="cli-inexistant")
        d["lastTurnEdgeAt"] = NOW - 60_000
        self.assertEqual(collect.classer_session(d, NOW)["etat"], "travaille")
        ouverte = {"port": 5001, "url": "http://localhost:5001", "type": "Plan à valider", "titre": "", "cible": "plan.md", "cli": "x"}
        s = collect.classer_session(d, NOW, revues=[ouverte])
        self.assertEqual((s["etat"], s["raison"]), ("attend toi", "elle a ouvert une revue Plannotator et attend ta décision"))
        self.assertEqual(s["revues"], [{"port": 5001, "url": "http://localhost:5001", "type": "Plan à valider", "titre": "", "cible": "plan.md"}])

    def test_les_choix_proposes_par_la_session(self):
        actions = [{"label": "Option A"}, {"action": "commit"}, {"label": "Merger", "action": "merge"}, {"label": "Option B"}]
        s = self.classer(question("Laquelle ?", actions), FIN)
        self.assertEqual((s["choix"], s["reco"]), (["Option A", "Option B"], "Option A"))
        self.assertEqual(self.classer(question("Laquelle ?"), FIN)["choix"], [])
        # Au plus quatre, chacun coupé à 60 caractères.
        s = self.classer(question("Laquelle ?", [{"label": f"Choix {i} " + "mot " * 20} for i in range(6)]), FIN)
        self.assertEqual(len(s["choix"]), 4)
        self.assertEqual(len(s["choix"][0]), 60)


class Accords(unittest.TestCase):
    def direct(self, texte, cfg=None):
        d = session("blocked", HEURE)
        d["postTurnSummary"]["needs_action"] = texte
        s = collect.classer_session(d, NOW, accords=collect.mots_accord(cfg or {}))
        self.assertEqual(s["etat"], "attend toi")
        return s.get("direct")

    def test_une_question_qui_demande_un_accord(self):
        self.assertTrue(self.direct("Je merge la PR ?"))
        self.assertTrue(self.direct("Je pousse la branche ?"))
        self.assertTrue(self.direct("OK pour le PUSH ?"))
        self.assertTrue(self.direct("On déploie en prod ?"))
        self.assertTrue(self.direct("Tu poses feu-vert ?", {"labelOk": "feu-vert"}))
        self.assertFalse(self.direct("Tu poses feu-vert ?"))
        self.assertFalse(self.direct("Option A ou B pour l'étape 3 ?"))
        # Seulement au début d'un mot.
        self.assertFalse(self.direct("Le bug émerge-t-il encore ?"))

    def test_la_liste_des_reglages(self):
        self.assertFalse(self.direct("Je merge la PR ?", {"accordsDirects": ["envoi"]}))
        self.assertTrue(self.direct("J'envoie le courriel ?", {"accordsDirects": ["envoi"]}))
        self.assertTrue(self.direct("Tu poses feu-vert ?", {"accordsDirects": ["envoi"], "labelOk": "feu-vert"}))
        self.assertFalse(self.direct("Je merge la PR ?", {"accordsDirects": False, "labelOk": "feu-vert"}))
        self.assertFalse(self.direct("Je merge la PR ?", {"accordsDirects": []}))
        self.assertEqual(collect.mots_accord({"accordsDirects": False, "labelOk": "x"}), [])
        self.assertIn("merg", collect.mots_accord({}))

    def test_la_question_en_entier(self):
        d = session("blocked", HEURE)
        d["postTurnSummary"]["needs_action"] = "mot " * 100
        self.assertEqual(len(collect.classer_session(d, NOW)["detail"]), 300)


class Rattachement(unittest.TestCase):
    def test_chaque_revue_sur_la_ligne_de_sa_session(self):
        import tempfile, time as t
        maintenant = int(t.time() * 1000)
        with tempfile.TemporaryDirectory() as dossier:
            os.makedirs(os.path.join(dossier, "a", "b"))
            def poser(nom, cli, **plus):
                d = session("completed", HEURE, sessionId=nom, cliSessionId=cli, **plus)
                d["lastActivityAt"] = d["lastTurnEdgeAt"] = maintenant - HEURE
                d["postTurnSummary"]["needs_action"] = ""
                json.dump(d, open(os.path.join(dossier, "a", "b", f"{nom}.json"), "w"))
            poser("local_un", "cli-essai-un")
            poser("local_deux", "cli-essai-deux")
            # Archivée mais suivie : sa revue ouverte la garde « attend toi ».
            poser("local_trois", "cli-essai-trois", isArchived=True, title="Suivie : la suite")
            def ouverte(port, cli):
                return {"port": port, "url": f"http://localhost:{port}", "type": "Plan à valider", "session": "", "sessionId": "",
                        "cli": cli, "titre": f"Plan {port}", "cible": "plan.md"}
            ouvertes = [ouverte(5001, "cli-essai-un"), ouverte(5002, "cli-essai-un"), ouverte(5003, "cli-essai-trois"),
                        ouverte(5004, "cli-ailleurs"), ouverte(5005, "cli-essai-moi")]
            ancien, collect.SESSIONS = collect.SESSIONS, dossier
            try:
                liste, _ = collect.sessions("cli-essai-moi", ["suivie"], {}, [], ouvertes)
            finally:
                collect.SESSIONS = ancien
            par_id = {s["id"]: s for s in liste}
            un = par_id["local_un"]
            self.assertEqual((un["etat"], un["raison"]), ("attend toi", "elle a ouvert une revue Plannotator et attend ta décision"))
            self.assertEqual([r["port"] for r in un["revues"]], [5001, 5002])
            self.assertEqual(set(un["revues"][0]), {"port", "url", "type", "titre", "cible"})
            self.assertEqual(liste[0]["etat"], "attend toi")
            self.assertEqual(par_id["local_deux"]["etat"], "fini")
            self.assertNotIn("revues", par_id["local_deux"])
            self.assertEqual(par_id["local_trois"]["etat"], "attend toi")
            # Restent à part : celle d'une session inconnue et celle de la session qui affiche le panneau.
            reste = collect.revues_sans_ligne(ouvertes, liste)
            self.assertEqual([r["port"] for r in reste], [5004, 5005])
            self.assertTrue(all("cli" not in r for r in reste))


def gh_simule(reponses):
    """Un lanceur de commandes qui ne touche pas au réseau : la réponse de chaque commande `gh`, selon son
    sous-commande (« issue », « pr », « run ») ; None : `gh` échoue. Garde les commandes reçues."""
    recus = []

    def lancer(argv, timeout=20, cwd=None):
        recus.append((list(argv), timeout))
        r = reponses.get(argv[1])
        if r is None:
            return 1, ""
        return 0, r if isinstance(r, str) else json.dumps(r)
    lancer.recus = recus
    return lancer


T0 = 1_794_926_096_000  # 17/11 14:34:56 UTC


def passage(statut, conclusion, ms, url="https://example.invalid/run/1"):
    return {"status": statut, "conclusion": conclusion, "createdAt": iso(ms), "url": url}


class Priorites(unittest.TestCase):
    def setUp(self):
        import tempfile
        collect.regler_fuseau("Europe/Paris")
        self.dossier = tempfile.TemporaryDirectory()

    def tearDown(self):
        collect.regler_fuseau(None)
        self.dossier.cleanup()

    def ecrire(self, contenu):
        with open(os.path.join(self.dossier.name, "priorites.json"), "w") as f:
            f.write(contenu if isinstance(contenu, str) else json.dumps(contenu))
        return collect.lire_priorites(self.dossier.name)

    def verrou(self, v, reponses=None, repo="moi/depot"):
        lu = self.ecrire({"verrous": [v]})["verrous"][0]
        lancer = gh_simule(reponses or {})
        return collect.etat_verrou(lu, repo, lancer), lancer.recus

    def test_mot_entier_sans_tenir_compte_de_la_casse(self):
        mots = ["lancement"]
        self.assertTrue(collect.est_prioritaire("Démo lancement 2", mots))
        self.assertTrue(collect.est_prioritaire("LANCEMENT : la page", mots))
        self.assertTrue(collect.est_prioritaire("Préparer le lancement.", mots))
        self.assertFalse(collect.est_prioritaire("Le relancement du site", mots))
        self.assertFalse(collect.est_prioritaire("lancements", mots))
        self.assertFalse(collect.est_prioritaire("Démo lancement 2", []))
        self.assertFalse(collect.est_prioritaire(None, mots))
        # Un mot avec des caractères spéciaux est pris tel quel.
        self.assertTrue(collect.est_prioritaire("Version 2.0 (bêta)", ["2.0"]))
        self.assertFalse(collect.est_prioritaire("Version 210", ["2.0"]))

    def test_le_vrai_titre_d_une_session_epinglee(self):
        import tempfile, time as t
        maintenant = int(t.time() * 1000)
        with tempfile.TemporaryDirectory() as dossier:
            os.makedirs(os.path.join(dossier, "a", "b"))
            def poser(nom, titre):
                d = session("completed", HEURE, sessionId=nom, title=titre)
                d["lastActivityAt"] = d["lastTurnEdgeAt"] = maintenant - HEURE
                json.dump(d, open(os.path.join(dossier, "a", "b", f"{nom}.json"), "w"))
            poser("local_un", "Démo lancement 2")
            poser("local_deux", "Coordination")
            poser("local_trois", "Le relancement")
            epingles = [{"titre": "démo", "nom": "Coordinateur"}, {"titre": "coordination", "nom": "Lancement"}]
            ancien, collect.SESSIONS = collect.SESSIONS, dossier
            try:
                liste, _ = collect.sessions("moi", (), {}, epingles, (), (), True, ["lancement"])
                sans, _ = collect.sessions("moi", (), {}, epingles)
            finally:
                collect.SESSIONS = ancien
            par_id = {s["id"]: s for s in liste}
            # Prioritaire par son vrai titre, affichée sous son surnom.
            self.assertEqual((par_id["local_un"]["titre"], par_id["local_un"].get("prioritaire")), ("Coordinateur", True))
            # Un surnom qui contient le mot ne compte pas.
            self.assertNotIn("prioritaire", par_id["local_deux"])
            self.assertNotIn("prioritaire", par_id["local_trois"])
            # Sans mots, aucune session ne porte la marque.
            self.assertTrue(all("prioritaire" not in s for s in sans))

    def test_pr_prioritaire_par_sa_session_ou_par_son_titre(self):
        liste = [{"numero": 1, "titre": "Corrige le formulaire"}, {"numero": 2, "titre": "Lancement : la page d'accueil"},
                 {"numero": 3, "titre": "Autre chose"}, {"numero": 4, "titre": "Le relancement"}]
        auteurs = {"1": {"id": "local_un", "cli": "c1", "activite": 1}, "3": {"id": "local_trois", "cli": "c3", "activite": 1}}
        titres = {"local_un": "Démo lancement 2", "local_trois": "Ménage"}
        collect.marquer_prs(liste, auteurs, titres, ["lancement"])
        self.assertEqual([p.get("prioritaire", False) for p in liste], [True, True, False, False])
        # Sans mots : aucune marque. Sans liste (GitHub muet) : rien ne casse.
        autre = [{"numero": 2, "titre": "Lancement"}]
        collect.marquer_prs(autre, {}, {}, [])
        self.assertNotIn("prioritaire", autre[0])
        collect.marquer_prs(None, {}, {}, ["lancement"])

    def test_le_titre_des_sessions_qui_ont_ouvert_les_pr(self):
        import tempfile
        with tempfile.TemporaryDirectory() as dossier:
            os.makedirs(os.path.join(dossier, "a", "b"))
            d = session("completed", HEURE, [pr("OPEN", prNumber=34)], sessionId="local_un", cliSessionId="c1", title="Démo lancement 2")
            json.dump(d, open(os.path.join(dossier, "a", "b", "local_un.json"), "w"))
            ancien, collect.SESSIONS = collect.SESSIONS, dossier
            try:
                titres = {}
                auteurs = collect.auteurs_des_pr(titres)
                sans = collect.auteurs_des_pr()
            finally:
                collect.SESSIONS = ancien
        self.assertEqual(titres, {"local_un": "Démo lancement 2"})
        # La sortie « auteurs » ne change pas.
        self.assertEqual(auteurs, sans)
        self.assertEqual(set(auteurs["34"]), {"id", "cli", "activite"})

    def test_fichier_absent_illisible_ou_mal_type(self):
        self.assertIsNone(collect.lire_priorites(self.dossier.name))
        self.assertIsNone(collect.priorites_sortie(None, "moi/depot", True))
        for faux in ("{ pas du json", "[1, 2]", '"texte"', "null"):
            lu = self.ecrire(faux)
            self.assertEqual(lu, {"erreur": "priorites.json illisible"}, faux)
            self.assertEqual(collect.priorites_sortie(lu, "moi/depot", True), {"erreur": "priorites.json illisible"})
        # De mauvais types : ignorés, le reste tient.
        lu = self.ecrire({"titre": 3, "mots": ["lancement", 4, "", None], "replierLeReste": "oui",
                          "verrous": [{"texte": "Relecture finale", "fait": False}, "bruit", {"fait": True}, {"texte": 5, "fait": True},
                                      {"texte": "Sans source"}, {"texte": "Ticket mal écrit", "issue": "douze"}]})
        self.assertEqual(lu["titre"], "Priorités")
        self.assertEqual(lu["mots"], ["lancement"])
        self.assertFalse(lu["replierLeReste"])
        self.assertEqual([v["texte"] for v in lu["verrous"]], ["Relecture finale", "Sans source", "Ticket mal écrit"])
        lu = self.ecrire({"mots": "lancement", "verrous": {"texte": "x"}})
        self.assertEqual((lu["mots"], lu["verrous"]), ([], []))
        # Lisible : titre, replierLeReste, verrous ; pas les mots.
        lu = self.ecrire({"titre": "Lancement", "mots": ["lancement"], "replierLeReste": True,
                          "verrous": [{"texte": "Relecture finale", "fait": True}]})
        self.assertEqual(collect.priorites_sortie(lu, "", True),
                         {"titre": "Lancement", "replierLeReste": True,
                          "verrous": [{"texte": "Relecture finale", "etat": "leve", "detail": "fait", "url": ""}]})

    def test_huit_verrous_au_plus(self):
        lu = self.ecrire({"verrous": [{"texte": f"Verrou {i}", "fait": True} for i in range(12)]})
        self.assertEqual(len(lu["verrous"]), 8)
        self.assertEqual(lu["verrous"][-1]["texte"], "Verrou 7")
        self.assertEqual(len(collect.priorites_sortie(lu, "", True)["verrous"]), 8)

    def test_sans_github_les_verrous_valent_null(self):
        lu = self.ecrire({"titre": "Lancement", "verrous": [{"texte": "Dernier ticket bloquant", "issue": 12}, {"texte": "x", "fait": True}]})
        lancer = gh_simule({"issue": {"state": "OPEN", "url": "u"}})
        self.assertEqual(collect.priorites_sortie(lu, "moi/depot", False, lancer),
                         {"titre": "Lancement", "replierLeReste": False, "verrous": None})
        self.assertEqual(lancer.recus, [])

    def test_ticket_ouvert_ou_ferme(self):
        r, recus = self.verrou({"texte": "Dernier ticket bloquant", "issue": 12},
                               {"issue": {"state": "OPEN", "url": "https://example.invalid/issues/12"}})
        self.assertEqual(r, {"texte": "Dernier ticket bloquant", "etat": "bloque", "detail": "ticket #12 ouvert",
                             "url": "https://example.invalid/issues/12"})
        self.assertEqual(recus, [(["gh", "issue", "view", "12", "--repo", "moi/depot", "--json", "state,url"], 20)])
        r, _ = self.verrou({"texte": "Dernier ticket bloquant", "issue": 12}, {"issue": {"state": "CLOSED", "url": "u"}})
        self.assertEqual((r["etat"], r["detail"]), ("leve", "ticket #12 fermé"))

    def test_pr_mergee_ouverte_ou_fermee(self):
        for etat, attendu in (("MERGED", ("leve", "PR #34 mergée")), ("OPEN", ("bloque", "PR #34 pas encore mergée")),
                              ("CLOSED", ("bloque", "PR #34 fermée sans merge"))):
            r, recus = self.verrou({"texte": "Migration des données", "pr": 34},
                                   {"pr": {"state": etat, "url": "https://example.invalid/pull/34"}})
            self.assertEqual((r["etat"], r["detail"], r["url"]), (*attendu, "https://example.invalid/pull/34"), etat)
            self.assertEqual(recus[0][0], ["gh", "pr", "view", "34", "--repo", "moi/depot", "--json", "state,url"])

    def test_workflow(self):
        v = {"texte": "Contrôles de la branche principale", "workflow": "ci.yml", "branche": "main"}
        quand = collect.date_courte(T0).replace(" ", " à ")
        self.assertEqual(quand, "17/11 à 15:34")
        # Rouge.
        r, recus = self.verrou(v, {"run": [passage("completed", "failure", T0, "https://example.invalid/run/9"),
                                           passage("completed", "success", T0 - 3 * HEURE)]})
        self.assertEqual(r, {"texte": v["texte"], "etat": "bloque", "detail": f"rouge depuis le {quand}",
                             "url": "https://example.invalid/run/9"})
        self.assertEqual(recus, [(["gh", "run", "list", "--repo", "moi/depot", "--workflow", "ci.yml", "--branch", "main",
                                   "--limit", "10", "--json", "status,conclusion,createdAt,url"], 20)])
        # Verte.
        r, _ = self.verrou(v, {"run": [passage("completed", "success", T0), passage("completed", "failure", T0 - HEURE)]})
        self.assertEqual((r["etat"], r["detail"]), ("leve", f"verte depuis le {quand}"))
        # En cours.
        r, _ = self.verrou(v, {"run": [passage("in_progress", "", T0), passage("completed", "success", T0 - HEURE)]})
        self.assertEqual((r["etat"], r["detail"]), ("cours", f"en cours depuis le {quand}"))
        # Un passage annulé ou sauté est ignoré : le précédent compte.
        r, _ = self.verrou(v, {"run": [passage("completed", "cancelled", T0 + HEURE), passage("completed", "skipped", T0 + HEURE),
                                       passage("completed", "success", T0)]})
        self.assertEqual((r["etat"], r["detail"]), ("leve", f"verte depuis le {quand}"))
        # Deux passages du même lancement, dont un rouge : rouge, à l'heure du plus récent.
        r, _ = self.verrou(v, {"run": [passage("completed", "success", T0, "https://example.invalid/run/2"),
                                       passage("completed", "failure", T0 - 60_000, "https://example.invalid/run/1")]})
        self.assertEqual((r["etat"], r["detail"], r["url"]), ("bloque", f"rouge depuis le {quand}", "https://example.invalid/run/2"))
        # Un rouge plus ancien que deux minutes est un autre lancement.
        r, _ = self.verrou(v, {"run": [passage("completed", "success", T0), passage("completed", "failure", T0 - 180_000)]})
        self.assertEqual(r["etat"], "leve")
        # Aucun passage, ou rien que des annulés.
        for vide in ([], [passage("completed", "cancelled", T0)]):
            r, _ = self.verrou(v, {"run": vide})
            self.assertEqual((r["etat"], r["detail"], r["url"]), ("inconnu", "aucun passage", ""))
        # Une autre issue n'est jamais « levé ».
        r, _ = self.verrou(v, {"run": [passage("completed", "neutral", T0)]})
        self.assertEqual(r["etat"], "inconnu")
        # Sans branche : pas d'option --branch.
        _, recus = self.verrou({"texte": "CI", "workflow": "ci.yml"}, {"run": []})
        self.assertNotIn("--branch", recus[0][0])

    def test_tenu_a_la_main(self):
        cas = [({"fait": True}, ("leve", "fait")), ({"fait": False}, ("bloque", "à faire")),
               ({"fait": True, "depuis": "2026-01-15"}, ("leve", "fait, noté le 15/01")),
               ({"fait": False, "depuis": "2026-01-15"}, ("bloque", "à faire, noté le 15/01")),
               ({"fait": False, "depuis": "15/01/2026"}, ("bloque", "à faire")),
               ({"fait": False, "depuis": "2026-02-31"}, ("bloque", "à faire"))]
        for v, attendu in cas:
            r, recus = self.verrou({"texte": "Relecture finale", **v}, repo="")
            self.assertEqual((r["etat"], r["detail"], r["url"]), (*attendu, ""), v)
            self.assertEqual(recus, [])

    def test_github_muet_pas_de_depot_source_inconnue(self):
        for v in ({"texte": "t", "issue": 12}, {"texte": "t", "pr": 34}, {"texte": "t", "workflow": "ci.yml"}):
            # GitHub ne répond pas.
            r, _ = self.verrou(v, {})
            self.assertEqual((r["etat"], r["detail"], r["url"]), ("inconnu", "GitHub ne répond pas", ""), v)
            # Réponse illisible.
            r, _ = self.verrou(v, {"issue": "pas du json", "pr": "{ x", "run": "<html>"})
            self.assertEqual((r["etat"], r["detail"]), ("inconnu", "GitHub ne répond pas"), v)
            # Réponse d'une forme inattendue.
            r, _ = self.verrou(v, {"issue": [], "pr": {"state": "DRAFT"}, "run": {"x": 1}})
            self.assertEqual((r["etat"], r["detail"]), ("inconnu", "GitHub ne répond pas"), v)
            # Pas de dépôt réglé : aucun appel.
            r, recus = self.verrou(v, {"issue": {"state": "CLOSED"}}, repo="")
            self.assertEqual((r["etat"], r["detail"]), ("inconnu", "aucun dépôt réglé"), v)
            self.assertEqual(recus, [])
        r, recus = self.verrou({"texte": "Sans source"})
        self.assertEqual((r["etat"], r["detail"], r["url"]), ("inconnu", "source inconnue", ""))
        self.assertEqual(recus, [])
        r, _ = self.verrou({"texte": "Mal écrit", "issue": "douze", "fait": "oui"})
        self.assertEqual(r["detail"], "source inconnue")

    def test_la_sortie_complete_avec_et_sans_github(self):
        import contextlib, io, sys, tempfile
        with tempfile.TemporaryDirectory() as racine:
            reglages = os.path.join(racine, "reglages")
            os.makedirs(reglages)
            json.dump({"repo": "moi/depot", "plannotator": False, "qct": False}, open(os.path.join(reglages, "config.json"), "w"))
            sessions_app = os.path.join(racine, "app", "a", "b")
            os.makedirs(sessions_app)
            for nom, titre, prs_ in (("local_un", "Démo lancement 2", [pr("OPEN", prNumber=34)]), ("local_deux", "Ménage", [pr("OPEN", prNumber=35)])):
                d = session("completed", HEURE, prs_, sessionId=nom, cliSessionId=f"cli-essai-{nom}", title=titre)
                json.dump(d, open(os.path.join(sessions_app, f"{nom}.json"), "w"))
            def une_pr(n, titre):
                return {"number": n, "title": titre, "url": f"u{n}", "labels": [], "isDraft": False, "statusCheckRollup": [],
                        "baseRefName": "dev", "headRefName": f"b{n}", "updatedAt": "2026-01-01T10:00:00Z", "mergeable": "MERGEABLE", "body": ""}
            appels = []
            def lancer(argv, timeout=20, cwd=None):
                appels.append(list(argv))
                if argv[:3] == ["gh", "pr", "list"]:
                    return 0, json.dumps([une_pr(34, "Formulaire"), une_pr(35, "Lancement : la page"), une_pr(36, "Autre")]
                                         if "open" in argv else [])
                if argv[:3] == ["gh", "issue", "view"]:
                    return 0, json.dumps({"state": "OPEN", "url": "https://example.invalid/issues/12"})
                return 1, ""
            sauve = (collect.run, collect.SESSIONS, collect.LAUNCH, collect.HOME, sys.argv)
            collect.run, collect.SESSIONS = lancer, os.path.join(racine, "app")
            collect.LAUNCH, collect.HOME = os.path.join(racine, "launch.json"), racine
            def sortie(*drapeaux):
                sys.argv = ["collect.py", os.path.join(reglages, "config.json"), "cli-1", *drapeaux]
                tampon = io.StringIO()
                with contextlib.redirect_stdout(tampon):
                    collect.main()
                return json.loads(tampon.getvalue())
            try:
                # Sans fichier : ni « priorites », ni « prioritaire » nulle part.
                for drapeaux in ((), ("--prs",)):
                    d = sortie(*drapeaux)
                    self.assertNotIn("priorites", d)
                    self.assertNotIn("prioritaire", json.dumps(d))
                json.dump({"titre": "Lancement", "mots": ["lancement"], "verrous": [{"texte": "Dernier ticket bloquant", "issue": 12}]},
                          open(os.path.join(reglages, "priorites.json"), "w"))
                d = sortie()
                self.assertEqual(d["priorites"], {"titre": "Lancement", "replierLeReste": False, "verrous": None})
                self.assertEqual({s["id"]: s.get("prioritaire", False) for s in d["sessions"]}, {"local_un": True, "local_deux": False})
                self.assertFalse(any(a[:3] == ["gh", "issue", "view"] for a in appels))
                d = sortie("--prs")
                self.assertEqual(d["priorites"]["verrous"], [{"texte": "Dernier ticket bloquant", "etat": "bloque",
                                                              "detail": "ticket #12 ouvert", "url": "https://example.invalid/issues/12"}])
                # #34 par sa session, #35 par son titre ; « auteurs » sans titre.
                self.assertEqual({p["numero"]: p.get("prioritaire", False) for p in d["prs"]}, {34: True, 35: True, 36: False})
                self.assertEqual(set(d["auteurs"]["34"]), {"id", "cli", "activite"})
            finally:
                collect.run, collect.SESSIONS, collect.LAUNCH, collect.HOME, sys.argv = sauve

    def test_la_resolution_passe_par_run_par_defaut(self):
        lu = self.ecrire({"verrous": [{"texte": "t", "issue": 12}]})
        vrai = collect.run
        collect.run = gh_simule({"issue": {"state": "CLOSED", "url": "u"}})
        try:
            sortie = collect.priorites_sortie(lu, "moi/depot", True)
        finally:
            collect.run = vrai
        self.assertEqual(sortie["verrous"][0]["etat"], "leve")


if __name__ == "__main__":
    unittest.main()
