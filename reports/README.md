# Rapports du mode ombre

Chaque matin, l'agent open source et l'agent en production tournent à la même heure, à partir
du même état. Vers 10 h 45, `radar compare --recheck --push` ajoute ici :

- `AAAA-MM-JJ.md` : nouveaux vols et hôtels trouvés par chacun, recouvrement, expirations,
  contre-vérification immédiate des écarts sur Google Flights ;
- `history.csv` : une ligne par jour, pour suivre la convergence avant de basculer en mode réel.
