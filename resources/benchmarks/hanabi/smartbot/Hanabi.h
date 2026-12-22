// Seat-only subset of the Hanabi API for the pinned MIT SmartBot sources.
// Ordinal colors 0..4 are mapped bijectively to HLE's R,Y,G,W,B by the host.
#pragma once
#include <array>
#include <cassert>
#include <stdexcept>
#include <string>
#include <vector>
#include <utility>

namespace Hanabi {
enum Color : int { RED, ORANGE, YELLOW, GREEN, BLUE };
enum Value : int { ONE=1, TWO, THREE, FOUR, FIVE };
constexpr int NUMCOLORS = 5;
inline Color& operator++(Color& c) { return c = Color(int(c)+1); }
inline Value& operator++(Value& v) { return v = Value(int(v)+1); }
inline Value& operator--(Value& v) { return v = Value(int(v)-1); }
struct Card {
    Color color;
    Value value;
    Card(Color c, int v) : color(c), value(Value(v)) {}
    int count() const { return value == ONE ? 3 : value == FIVE ? 1 : 2; }
    bool operator==(const Card& b) const { return color == b.color && value == b.value; }
    bool operator!=(const Card& b) const { return !(*this == b); }
};
struct Pile {
    int height = 0;
    int size() const { return height; }
    bool nextValueIs(int v) const { return v == height+1; }
};
struct CardIndices {
    int mask;
    bool contains(int i) const { return i >= 0 && i < 5 && (mask & (1 << i)); }
};
struct Server {
    int active, own_size, hints, lives, deck;
    std::array<Pile,5> piles;
    std::vector<Card> partner;
    Card revealed{RED, ONE};
    std::pair<char,int> choice{'?',-1};

    int whoAmI() const { return 0; }
    int numPlayers() const { return 2; }
    int activePlayer() const { return active; }
    int sizeOfHandOfPlayer(int p) const { return p ? int(partner.size()) : own_size; }
    const std::vector<Card>& handOfPlayer(int p) const {
        if (p != 1) throw std::logic_error("No access to own hand");
        return partner;
    }
    const Pile& pileOf(Color c) const { return piles.at(c); }
    int cardsRemainingInDeck() const { return deck; }
    int hintStonesRemaining() const { return hints; }
    bool discardingIsAllowed() const { return hints < 8; }
    int mulligansRemaining() const { return lives; }
    int mulligansUsed() const { return 3-lives; }
    Card activeCard() const { return revealed; }
    void pleasePlay(int i) { choice = {'P',i}; }
    void pleaseDiscard(int i) { choice = {'D',i}; }
    void pleaseGiveColorHint(int, Color c) { choice = {'C',int(c)}; }
    void pleaseGiveValueHint(int, Value v) { choice = {'R',int(v)-1}; }
};
struct Bot {
    virtual ~Bot() = default;
    virtual void pleaseObserveBeforeMove(const Server&) = 0;
    virtual void pleaseMakeMove(Server&) = 0;
    virtual void pleaseObserveBeforeDiscard(const Server&,int,int) = 0;
    virtual void pleaseObserveBeforePlay(const Server&,int,int) = 0;
    virtual void pleaseObserveColorHint(const Server&,int,int,Color,CardIndices) = 0;
    virtual void pleaseObserveValueHint(const Server&,int,int,Value,CardIndices) = 0;
    virtual void pleaseObserveAfterMove(const Server&) = 0;
};
}
