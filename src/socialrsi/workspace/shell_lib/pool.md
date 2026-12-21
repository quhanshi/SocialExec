
Small finite pools

    from w.pool import allocations, marginals
    print(list(allocations([2, 1], total=2)))  # [(1, 1), (2, 0)]
    print(marginals({'A': 2, 'B': 1}, [{'A'}, {'A', 'B'}]))
    # [{'A': 1.0}, {'A': 0.5, 'B': 0.5}]

Omit total for every bounded allocation. Supply your own scores.
For marginals, give remaining counts and one set of allowed labels per
slot. Tuple labels work. Use fresh data each turn. Subtract known items
once and include unknown slots in the pool. Negative counts or impossible
constraints raise ValueError. Missing labels have zero copies. Probabilities
assume uniform draws without replacement given only those constraints.

