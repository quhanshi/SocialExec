// A private process per episode. Read public turns only, with focal seat normalized to 0.
#include <iostream>
#include "SmartBot.h"

int main() {
    using namespace Hanabi;
    Server s{};
    SmartBot bot(0,2,5);
    while (std::cin >> s.active >> s.own_size >> s.hints >> s.lives >> s.deck) {
        for (auto& pile : s.piles) std::cin >> pile.height;
        int n;
        if (!(std::cin >> n) || n < 0 || n > 5) return 2;
        s.partner.clear();
        for (int i=0; i<n; ++i) {
            int c, r;
            if (!(std::cin >> c >> r) || c<0 || c>4 || r<0 || r>4) return 2;
            s.partner.emplace_back(Color(c), r+1);
        }
        bot.pleaseObserveBeforeMove(s);
        if (s.active == 0) {
            s.choice = {'?',-1};
            bot.pleaseMakeMove(s);
            std::cout << s.choice.first << " " << s.choice.second << std::endl;
        }
        // Read the *subsequent* public observation only after any decision.
        char k;
        int i, a, b;
        if (!(std::cin >> k >> i >> a >> b)) break;
        if (k == 'C') bot.pleaseObserveColorHint(s, s.active, 1-s.active, Color(i), CardIndices{a});
        else if (k == 'R') bot.pleaseObserveValueHint(s, s.active, 1-s.active, Value(i+1), CardIndices{a});
        else if (k == 'P' || k == 'D') {
            if (a<0 || a>4 || b<0 || b>4) return 2;
            s.revealed = Card(Color(a), b+1);
            if (k == 'P') bot.pleaseObserveBeforePlay(s, s.active, i);
            else bot.pleaseObserveBeforeDiscard(s, s.active, i);
        } else return 2;
        bot.pleaseObserveAfterMove(s);
    }
}
