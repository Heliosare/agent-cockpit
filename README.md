# agent-cockpit

**English** — A Claude Code pane, shown next to the chat in the desktop app: your Claude sessions and the open PRs of a GitHub repo in one table sorted by priority (« À toi » / yours, « En cours » / running, « Bloqué » / blocked), plus your repeated tasks and local servers as buttons. Buttons only send an instruction to Claude or open a link: none merges, pushes or starts a server by itself. The UI is in French.

Install, at a Claude Code prompt in a terminal:

```
/plugin install agent-cockpit --marketplace Heliosare/agent-cockpit
```

Then type `/cockpit`. Settings: `~/.claude/agent-cockpit/config.json`, created on first run; see `config.example.json`. Needs macOS, the Claude desktop app, `gh` signed in, `/usr/bin/python3`.

Contributions welcome: open an issue, or a pull request with the tests passing (see « Contribuer » below). MIT licence.

---

**Français** — Un panneau pour Claude Code, affiché à côté du chat dans l'app de bureau : tes sessions Claude et les PR ouvertes d'un dépôt GitHub dans un seul tableau, trié par priorité.

![Le panneau : trois groupes, « À toi », « En cours » et « Bloqué », puis les tâches et les serveurs locaux](docs/apercu.png)

*Rendu simulé, avec des données d'exemple.*

## Ce qu'il montre

- **Tes priorités**, si tu en déclares (voir « Priorités ») : tout en haut, ce qui bloque ton projet prioritaire et ce qui t'y attend.
- **Trois groupes**, sessions et PR mélangées : « À toi » (une revue Plannotator attend ta décision, une session t'attend ou est à relire, une PR est prête), « En cours », « Bloqué » (CI rouge, conflit, contrôle manquant). Un quatrième, « Terminé ou ancien », s'ouvre à la demande.
- **Sous une session qui t'attend** : sa question en entier, puis ce que tu peux y faire. Une revue Plannotator ouverte s'affiche sur la ligne de sa session, avec « Ouvrir dans Plannotator ». Une revue fermée sans décision le dit, avec « Faire rouvrir la revue ». Une question qui demande un merge, un push ou un accord se répond dans la session : le panneau propose seulement de l'ouvrir. Sinon, les réponses que la session a proposées, ou celles des réglages, en un clic.
- **Sous une PR en conflit** : « Résoudre le conflit », ou « sa session y travaille » quand la session qui a ouvert la PR s'en occupe déjà.
- **Trois colonnes** : l'état (une pastille de couleur), le titre, la date et l'heure. Un clic sur un en-tête trie les lignes à l'intérieur de chaque groupe.
- **Sur chaque ligne** : ▶ tester la PR en local, ↗ ouvrir la PR ou la session, ☐ cocher la PR pour un merge groupé.
- **Dessous** : tes tâches répétitives et tes serveurs locaux, en boutons, puis l'espace disque.

Les boutons ne font qu'envoyer une consigne à Claude ou ouvrir un lien. Aucun ne merge, ne pousse ni ne lance de serveur lui-même : c'est Claude qui agit, dans la session où tu as cliqué, avec ses règles habituelles.

## Ce qu'il faut

- macOS et l'app de bureau Claude : le panneau lit la liste des sessions que l'app garde sur ton ordinateur.
- `gh`, connecté à ton compte (`gh auth login`), pour lister les PR. Sans dépôt réglé, le panneau ne montre que les sessions.
- `/usr/bin/python3`, fourni avec les outils de développement d'Apple.

Testé avec Claude Code 2.1.325.

## Ce qu'il lit

Tout se passe sur ton ordinateur. Le panneau lit la liste des sessions de l'app (titres et états), `~/.claude/launch.json`, les ports locaux à l'écoute et l'espace disque. Il interroge GitHub avec ton `gh` pour le dépôt que tu as réglé, et l'adresse `santeProd` si tu en as donné une : ce sont ses seuls appels au réseau.

## Installer

Dans un terminal, à l'invite de Claude Code :

```
/plugin install agent-cockpit --marketplace Heliosare/agent-cockpit
```

Réponds `y` pour ajouter la source, puis choisis la portée « user ».

Depuis un shell :

```
claude plugin install agent-cockpit --marketplace Heliosare/agent-cockpit
```

Dans l'app de bureau, où `/plugin` ne s'exécute pas : clique sur + à côté de la zone de saisie, puis Plugins, « Add marketplace » avec `Heliosare/agent-cockpit`, puis « Add plugin ».

Ensuite, tape `/cockpit` dans une session pour ouvrir le panneau.

## Régler

Au premier lancement, le panneau pose `~/.claude/agent-cockpit/config.json`. Le crayon ✎ du panneau l'ouvre. Il est relu à chaque rafraîchissement : pas besoin de relancer quoi que ce soit.

| Réglage | Ce qu'il fait |
| --- | --- |
| `titre` | Le nom du panneau. |
| `repo` | Le dépôt GitHub dont on liste les PR, sous la forme `compte/dépôt`. Vide : pas de PR. |
| `depot` | Le dossier local de ce dépôt, pour compter ses worktrees. |
| `santeProd` | Une adresse à surveiller. Le panneau dit si elle répond. |
| `garde` | Un morceau du nom du contrôle qui doit être vert avant un merge. Vide : les autres contrôles décident seuls. |
| `labelOk` | Le label qui marque une PR approuvée. Il s'écrit sur sa ligne. Une PR sans ce label passe dans « À toi » avec l'état « OK à poser » quand sa garde est rouge, ou quand son texte dit que ton accord est requis (une rubrique au nom du label qui commence par « Requis »). |
| `brancheProd` | La branche de production. Ses PR portent la marque « prod » et ne se cochent qu'à la main, une par une. |
| `fuseau` | Le fuseau des dates, par exemple `Europe/Paris`. Vide : celui de l'ordinateur. |
| `joursAncien` | Après combien de jours sans mise à jour une PR bloquée est rangée avec les terminées (3 par défaut). |
| `ouvrirAuto` | `favorites` : le panneau s'ouvre tout seul dans les sessions mises en favori. `toujours` : dans toutes (il ne collecte que là où il est affiché). `jamais` : seulement avec `/cockpit`. |
| `rafraichirSecondes`, `prsSecondes` | Le rythme : les sessions et les serveurs toutes les 30 s, GitHub toutes les 90 s. |
| `taches` | Tes boutons : `court` (le texte du bouton), `libelle` (son nom complet) et `texte` (la consigne envoyée à Claude). |
| `piles` | Les serveurs locaux à toujours montrer : `nom`, `port`, et soit `lanceur` (son nom dans `~/.claude/launch.json`), soit `dossier` et `commande`. Ceux de `launch.json` qui tournent s'ajoutent tout seuls. |
| `consignes` | Pour réécrire ce que les boutons demandent à Claude : `tester`, `merger`, `lancer`, `ok`, `relais`, `conflit` et `rouvrir`. |
| `suivre` | Des débuts de titre, par exemple `["MVP"]`. Une session dont le titre commence ainsi reste visible une fois terminée, même archivée, dans un groupe « Suivi ». Elle est aussi listée dans son propre panneau. |
| `epingles` | Des sessions à garder tout en haut du tableau, sous un surnom : `[{ "titre": "début du titre", "nom": "Surnom" }]`. |
| *(fichier `a-faire.json`)* | À côté des réglages : ta liste « À faire (N) », montrée dans le groupe épinglé. `[{ "id": "t1", "texte": "…", "detail": "…", "pour": "AAAA-MM-JJ", "session": "local_…" }]`. Tu l'alimentes par « + À faire » sous une session qui t'attend, par `/cockpit afaire <texte>`, ou en demandant à Claude d'y écrire ; « ✓ » retire une ligne. |
| `plannotator` | Les revues Plannotator ouvertes (plan à valider, relecture avant commit, document à annoter) s'affichent sur la ligne de la session qui les a lancées, avec l'état « À valider » en tête de « À toi » : ce qui est relu (le titre du document, sinon son nom) et « Ouvrir dans Plannotator », qui rouvre la page de la revue. Une revue dont la session n'est pas listée s'affiche seule en tête de « À toi ». Quand la dernière revue d'une session s'est fermée ou arrêtée sans décision, sa ligne le dit, avec « Faire rouvrir la revue » : ce bouton demande seulement à la session de la rouvrir à l'identique (`consignes.rouvrir`). La décision se prend toujours dans Plannotator. Son dossier de données est trouvé tout seul ; donne un chemin pour en changer, ou `false` pour ne plus lire les revues. |
| `reponses` | Les réponses proposées sous une session qui t'a posé une question (par défaut : Oui, Non, Suis ta recommandation). Quand la session a proposé ses propres réponses, ce sont elles qui s'affichent, dans son ordre. Un clic envoie la réponse à cette session si elle tourne ; sinon elle part, comme ton propre message, dans la session qui affiche le panneau, qui la transmet (`consignes.relais`). Un envoi raté reste écrit en rouge sous la session. |
| `accordsDirects` | Des débuts de mots. Une question qui en contient un (au début d'un mot, majuscules ou non) demande un accord : elle se répond dans la session, et le panneau propose seulement de l'ouvrir. Par défaut : `merg`, `fusionn`, `push`, `pouss`, `commit`, `déploi`, `deploy`, `publie`, `publica`, `publish`, `supprim`, `delet`, `étiquette`, `label`, `release`, `production`, `en prod`, `vers prod`. Ta liste remplace celle-ci ; la valeur de `labelOk` s'y ajoute toujours. `false` ou `[]` coupe la règle. |
| `qct` | Le chemin d'un script de résumé (voir plus bas), ou `false` pour s'en passer. |

Un exemple (voir aussi `config.example.json`) :

```json
{
  "titre": "Mon projet",
  "repo": "mon-compte/mon-depot",
  "depot": "~/code/mon-depot",
  "brancheProd": "main",
  "taches": [
    { "court": "Suite", "libelle": "Quoi faire ensuite", "texte": "Dis-moi ce qui reste à faire et par quoi continuer." }
  ],
  "piles": [
    { "nom": "Web", "port": 3000, "lanceur": "web" }
  ]
}
```

### Réécrire une consigne

Une consigne est un texte à trous. Le panneau remplit les trous puis envoie le texte à Claude.

- `tester` : `{numero}`, `{titre}`, `{branche}`.
- `merger` : `{liste}` (les PR cochées, dans l'ordre) et `{nombre}`.
- `lancer` : `{nom}`, `{port}` et `{detail}` (comment démarrer la pile).
- `conflit` : `{numero}`, `{titre}`, `{branche}` et `{base}`. Sous une PR en conflit, « Résoudre le conflit » l'envoie à la session qui a ouvert la PR si elle tourne, sinon à la session du panneau. Aucun merge n'est proposé tant que le conflit est là.
- `relais` : `{session}`, `{id}`, `{question}` et `{mot}`. C'est le message qui part dans la session du panneau quand la session visée ne tourne pas.
- `rouvrir` : `{type}` (le type de la revue) et `{cible}` (ce qui était relu, ou « le même document »). C'est la demande de « Faire rouvrir la revue », envoyée à la session si elle tourne, sinon à la session du panneau, qui la transmet.
- `ok` : `{label}`, `{numero}`, `{titre}` et `{fichiers}` (les tests que la garde signale). C'est la demande du bouton qui apparaît sous une PR « OK à poser », quand `labelOk` est réglé : il demande d'abord confirmation, puis demande à Claude de poser le label, jamais de merger.

```json
{
  "consignes": {
    "merger": "Merge ces PR dans cet ordre : {liste}. Vérifie d'abord que la CI est verte."
  }
}
```

### Le résumé express

Si un script exécutable se trouve à `~/.claude/skills/qct/qct`, ou au chemin donné par `qct`, chaque session reçoit un bouton ≡. Pour les sessions de « À toi » et celles terminées depuis moins de trois jours, le panneau lance ce script dès que leur tour se termine, une fois par tour, et garde le résultat dans `~/.claude/agent-cockpit/resumes.json` : le bouton ne fait qu'afficher. Pour les autres sessions, le bouton le lance à la demande. Si le script imprime une ligne qui commence par `(qct :`, le panneau la prend pour une erreur : il l'affiche, ne garde pas ce résumé et réessaie dix minutes plus tard. Sans script, pas de bouton.

## Priorités

Pour voir d'un coup d'œil ce qui bloque ton projet prioritaire et ce qui t'y attend, pose `priorites.json` à côté des réglages (`~/.claude/agent-cockpit/priorites.json`). Il est relu à chaque rafraîchissement.

```json
{
  "titre": "Lancement",
  "mots": ["lancement"],
  "verrous": [
    { "texte": "Contrôles de la branche principale", "workflow": "ci.yml", "branche": "main" },
    { "texte": "Dernier ticket bloquant", "issue": 12 },
    { "texte": "Migration des données", "pr": 34 },
    { "texte": "Relecture finale", "fait": false, "depuis": "2026-01-15" }
  ],
  "replierLeReste": true
}
```

Le panneau ouvre alors un groupe tout en haut du tableau, avant « Épinglé », sous le nom `titre` (« Priorités » par défaut). La première ligne du panneau commence par lui : « Lancement : 3 verrous, 1 à toi ».

- `mots` : une session est prioritaire quand son vrai titre (pas son surnom d'épingle) contient un de ces mots, en mot entier, majuscules ou non : « Démo lancement 2 » oui, « relancement » non. Une PR l'est quand la session qui l'a ouverte l'est, ou quand son propre titre contient un de ces mots. Celles qui t'attendent (ce que « À toi » montrerait) montent dans le groupe, avec leurs boutons habituels, et ne sont plus comptées ailleurs. Les autres restent dans leur groupe.
- `verrous` : ce qui bloque, 8 au plus, chacun avec son `texte` et une source. Chacun s'affiche avec une pastille : « Bloque », « Levé », « En cours » ou « Inconnu », et ↗ pour l'ouvrir sur GitHub.
  - `workflow` (et `branche`, facultative) : le dernier lancement de ce workflow. Rouge : « Bloque » ; vert : « Levé » ; encore en cours : « En cours ». Les passages annulés ou sautés ne comptent pas.
  - `issue` : un ticket ouvert bloque, fermé il est levé.
  - `pr` : une PR mergée est levée ; ouverte, ou fermée sans merge, elle bloque.
  - `fait` : tenu à la main, `true` ou `false`, avec `depuis` (AAAA-MM-JJ) si tu veux noter le jour.

  Les verrous sont relus toutes les 90 s, avec les PR ; les sources GitHub dans le dépôt `repo`. Ce qui ne se lit pas (GitHub muet, pas de dépôt réglé, source inconnue) est « Inconnu », jamais « Levé ».
- `replierLeReste` : `true` replie au départ « Suivi », « En cours » et « Terminé depuis peu » ; leur bande reste, « déplier » les rouvre.

Sans ce fichier, le panneau est celui de toujours. Un fichier illisible le dit sous la première ligne, et le reste s'affiche comme sans fichier.

## Développer

```
claude plugin validate .
claude plugin test .
python3 tests/test_collect.py
```

- `hooks/register.tsx` dessine le panneau. `scripts/collect.py` rassemble les données et n'imprime que des champs choisis : titres, états, numéros.
- `outils/` sert à voir le panneau sans l'app, pour régler la mise en page.
- Sur l'app de bureau, un bouton affiche son `label` même s'il a des enfants. Le label d'une icône est donc le caractère lui-même, et son nom vit dans une carte de survol.

## Contribuer

Les issues et les pull requests sont les bienvenues.

1. Forke le dépôt et crée une branche.
2. Avant d'ouvrir la PR, lance les trois vérifications de la section « Développer » : elles doivent passer.
3. Garde le code générique : ce qui est propre à une équipe (dépôt, adresses, noms de piles, consignes) va dans les réglages, pas dans le code ni dans les tests.
4. Les boutons ne font qu'envoyer une consigne à Claude ou ouvrir un lien : aucun ne doit merger, pousser ou lancer quelque chose lui-même.

## Licence

MIT, voir [LICENSE](LICENSE).
