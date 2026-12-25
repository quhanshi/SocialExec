// Scorer process only. Emit observations before the discard and before each free
// decision. No seed, case id, unobserved card, future deal or branch id in a view.
#include <algorithm>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>
#include "hanabi_observation.h"
#include "util.h"

using namespace hanabi_learning_env;
using Move = HanabiMove;
using State = HanabiState;

void check(bool ok, const char* why) {
  if (!ok) throw std::runtime_error(why);
}

Move play(int slot) { return Move(Move::kPlay, slot, -1, -1, -1); }
Move hint(int color) { return Move(Move::kRevealColor, -1, 1, color, -1); }
Move ones() { return {Move::kRevealRank, -1, 1, -1, 0}; }

void step(State& s, int who, Move m) {
  check(s.CurPlayer() == who && s.MoveIsLegal(m), "illegal step");
  const auto legal = s.LegalMoves(who);
  check(std::find(legal.begin(), legal.end(), m) != legal.end(), "absent from legal list");
  s.ApplyMove(m);
}

void deal(State& s, int id) {
  Move m(Move::kDeal, -1, -1, id / 5, id % 5);
  check(id >= 0 && id < 25 && s.CurPlayer() < 0 && s.ChanceOutcomeIsLegal(m), "illegal deal");
  s.ApplyChanceOutcome(m);
}

std::string action(const Move& m) {
  switch (m.MoveType()) {
    case Move::kPlay: return "play:" + std::to_string(m.CardIndex());
    case Move::kDiscard: return "discard:" + std::to_string(m.CardIndex());
    case Move::kRevealColor: return std::string("color:") + ColorIndexToChar(m.Color());
    case Move::kRevealRank: return "rank:" + std::to_string(m.Rank());
    default: throw std::runtime_error("non-public action");
  }
}

template <class T, class F> void array(const T& items, F write) {
  std::cout << '[';
  bool first = true;
  for (const auto& item : items) {
    if (!first) std::cout << ',';
    write(item);
    first = false;
  }
  std::cout << ']';
}

void knowledge(const HanabiHand& hand) {
  array(hand.Knowledge(), [](const auto& k) {
    std::cout << "{\"colors\":\"";
    for (int i = 0; i < 5; ++i) if (k.ColorPlausible(i)) std::cout << ColorIndexToChar(i);
    std::cout << "\",\"ranks\":[";
    bool first = true;
    for (int i = 0; i < 5; ++i) if (k.RankPlausible(i)) {
      if (!first) std::cout << ',';
      std::cout << i;
      first = false;
    }
    std::cout << "]}";
  });
}

void view(const State& s, int seat) {
  const HanabiObservation v(s, seat);
  check(v.CurPlayerOffset() == 0, "not focal turn");
  std::cout << "{\"own\":";
  knowledge(v.Hands()[0]);
  std::cout << ",\"partner_knowledge\":";
  knowledge(v.Hands()[1]);
  std::cout << ",\"partner_cards\":";
  array(v.Hands()[1].Cards(), [](const auto& c) {
    std::cout << "[\"" << ColorIndexToChar(c.Color()) << "\"," << c.Rank() << "]";
  });
  std::cout << ",\"life\":" << v.LifeTokens() << ",\"information\":" << v.InformationTokens()
            << ",\"deck_size\":" << v.DeckSize() << ",\"fireworks\":{";
  for (int i = 0; i < 5; ++i) {
    if (i) std::cout << ',';
    std::cout << '"' << ColorIndexToChar(i) << "\":" << v.Fireworks()[i];
  }
  std::cout << "},\"legal\":";
  array(v.LegalMoves(), [](Move m) { std::cout << '"' << action(m) << '"'; });
  std::cout << ",\"history\":[";
  bool first = true;
  for (const auto& h : s.MoveHistory()) {
    if (h.move.MoveType() == Move::kDeal) continue;
    if (!first) std::cout << ',';
    first = false;
    std::cout << "{\"by\":\"" << (h.player == seat ? "self" : "partner")
              << "\",\"action\":\"" << action(h.move) << '"';
    if (h.move.MoveType() == Move::kPlay || h.move.MoveType() == Move::kDiscard) {
      std::cout << ",\"revealed\":[\"" << ColorIndexToChar(h.color) << "\"," << int(h.rank) << ']';
    } else {
      std::cout << ",\"touched\":[";
      bool comma = false;
      for (int i = 0; i < 5; ++i) if (h.reveal_bitmask & (1 << i)) {
        if (comma) std::cout << ',';
        std::cout << i;
        comma = true;
      }
      std::cout << ']';
    }
    std::cout << '}';
  }
  std::cout << "]}";
}

int main() {
  try {
    HanabiGame game({{"players","2"},{"hand_size","5"},{"observation_type","1"},
                     {"random_start_player","false"},{"seed","42"},{"colors","5"},{"ranks","5"}});
    std::string id;
    while (std::cin >> id) {
      int seat, delay, target, discard, hit, miss, aux, cards[12];
      check(bool(std::cin >> seat >> delay >> target >> discard >> hit >> miss >> aux), "bad header");
      for (int& card : cards) check(bool(std::cin >> card), "bad card");
      check((seat == 0 || seat == 1) && target >= 0 && target < 5 && target != discard
            && discard >= 0 && discard < 5 && aux >= 0 && aux < 5
            && hit >= 0 && hit < 5 && miss >= 0 && miss < 5 && hit != miss, "bad slots");
      State pre(&game, 0);
      for (int i = 0; i < 10; ++i) deal(pre, cards[i]);
      const int other = 1 - seat, col = cards[seat * 5 + target] / 5;
      const int after = target - int(discard < target);
      if (!seat) step(pre, seat, hint(aux));
      step(pre, other, hint(col));
      step(pre, seat, ones());
      step(pre, other, ones());
      auto known = [&](const State& s, int slot) {
        const auto& k = s.Hands()[seat].Knowledge()[slot];
        check(k.Color() == col && k.Rank() == 0, "unresolved target");
      };
      known(pre, target);
      std::cout << '[';
      view(pre, seat);
      step(pre, seat, Move(Move::kDiscard, discard, -1, -1, -1));
      deal(pre, cards[10]);
      if (delay) { step(pre, other, hint(col)); step(pre, seat, ones()); }
      known(pre, after);
      std::vector<Move> legal;
      int info = -1;
      for (int b = 0; b < 2; ++b) {
        State child(pre);
        step(child, other, play(b ? hit : miss));
        deal(child, cards[11]);
        check(child.Score() == 1 && child.LifeTokens() == 3, "partner play failed");
        if (!b) { legal = child.LegalMoves(seat); info = child.InformationTokens(); }
        check(legal == child.LegalMoves(seat) && info == child.InformationTokens(), "unbalanced");
        std::cout << ',';
        view(child, seat);
        // Verify all immediate consequences in separate copies. This data is
        // returned alongside the view for scoring, never in the observation.
        std::cout << ',';
        array(legal, [&](Move m) {
          State copy(child);
          step(copy, seat, m);
          std::cout << '[' << copy.Score() - child.Score() << ','
                    << copy.LifeTokens() - child.LifeTokens() << ']';
        });
        step(child, seat, play(after));
        check(child.Score() == 2 - b && child.LifeTokens() == 3 - b, "target consequence");
      }
      std::cout << "]\n";
    }
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
