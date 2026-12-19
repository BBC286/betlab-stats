# BetLab Stats
Chaque matin, un robot récupère les matchs de la veille (API-Football, plan gratuit) et met à jour une page de stats :
% de +0,5 / +1,5 / +2,5 / −3,5 / −4,5 / −5,5 buts, nuls, « les deux marquent », 1X et X2, par journée, par championnat et par équipe,
avec les tendances 7 et 30 jours, le profil de chaque championnat, les sélections les plus solides du jour et des combinés proposés.

- Secret GitHub nécessaire : `API_FOOTBALL_KEY`.
- Page : Settings → Pages → Deploy from a branch → `main` / `(root)`.
- Lancer à la main : onglet **Actions** → **BetLab Stats** → **Run workflow**.

Les probabilités sont des estimations statistiques. Compare toujours avec la cote réelle : une sélection n'a de valeur que si la cote du bookmaker est au-dessus de la « cote juste ».
