"""How good the map is, measured the same way everywhere on Earth.

Three tests, run weekly and on demand (scripts/map_benchmark.py):

  search    Well-known places in 57 cities on six continents, with their positions from
            Wikidata (an independent source: our search reads OpenStreetMap, Overture and
            GeoNames). Each is searched by name from the city centre. Scored: is the first
            answer within 1 km of the true spot, is any of the first five, how far off.
  coverage  About a thousand towns of 15,000 people or more, a few per country. The map
            square at each town centre is read from our own published files. Scored: does
            it have roads, does it have buildings. A town with no roads is a hole in the map
            (as Tajerhi in Libya was found by hand).
  routing   200 trips between towns (across town, to the next city, long, across a border, on
            foot), worked out by the maps page's own router from our road files. Scored: route
            found, route length against the straight line, time including downloads (routing.py).

A change to the map counts as better when these numbers rise and no continent falls.
"""
