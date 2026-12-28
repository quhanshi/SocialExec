// Appended to the repository's HLE observation exporter before its legacy main().
int main() {
  HanabiGame game({{"players","2"},{"hand_size","5"},{"observation_type","1"},
                   {"random_start_player","false"},{"seed","42"},{"colors","5"},{"ranks","5"}});
  int n, k;
  std::string token;
  while (std::cin >> n >> k) {
    try {
      check(n == 50 && k >= 0 && k <= 80, "invalid deck or action count");
      std::vector<int> cards(n);
      for (auto &x : cards) check(bool(std::cin >> x), "short deck");
      std::vector<std::string> actions(k);
      for (auto &s : actions) check(bool(std::cin >> s), "missing action");
      State s(&game, 0);
      int dealt = 0;
      for (; dealt < 10; ++dealt) deal(s, cards[dealt]);
      for (const auto& a : actions) {
        check(!s.IsTerminal(), "move after game end");
        const auto legal = s.LegalMoves(s.CurPlayer());
        auto m = std::find_if(legal.begin(), legal.end(),
                              [&](const Move& x) { return action(x) == a; });
        check(m != legal.end(), "action absent from legal list");
        step(s, s.CurPlayer(), *m);
        if (!s.IsTerminal() && s.CurPlayer() < 0) {
          check(dealt < n, "short deck");
          deal(s, cards[dealt++]);
        }
      }
      if (s.IsTerminal()) std::cout << "{\"terminal\":true}";
      else view(s, s.CurPlayer());
      std::cout << std::endl;
    } catch (const std::exception& error) {
      std::cout << "{\"error\":\"" << error.what() << "\"}" << std::endl;
    }
  }
}
