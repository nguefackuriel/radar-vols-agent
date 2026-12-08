# Shadow mode reports

Every morning the open source agent and the production agent run at the same time, from the
same state. Around 10:45, `radar compare --recheck --push` adds here:

- `YYYY-MM-DD.md`: new flights and hotels found by each agent, overlap, expired deals, and a
  second check of every difference on Google Flights right away;
- `history.csv`: one line per day, to follow how close the two agents are before going live.
