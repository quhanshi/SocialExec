"""List pairs with a successful room entry in the visible action records."""

from w import entered, people, rooms

print([
    (person.name, room.name)
    for person in people
    for room in rooms
    if entered(person, room)
])
