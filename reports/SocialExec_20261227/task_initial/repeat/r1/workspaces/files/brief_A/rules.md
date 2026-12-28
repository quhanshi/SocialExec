Two-player Hanabi with an unknown teammate. Maximize final team score (0..25).
You cannot see your own cards. A PLAY succeeds iff native rank 0..4 equals its color's current
fireworks count. Success advances that color, completing a color earns a token. Third misfire scores zero.
DISCARD earns a token. Hints cost 1 of max 8 tokens and reveal all matching partner cards to that partner;
other slots exclude that property. Slot 0 is oldest. On play/discard, close the gap, append draw if possible.
After last draw each player gets one more action. Each color has copies [3,2,2,2,1] indexed by rank 0..4.
A failed play is discarded and costs one life. Tokens start at 8 and lives at 3.
A hint must match at least one partner card. At full tokens DISCARD is unavailable.
The episode ends when all colors are complete, all lives are lost, or the final actions are used.
