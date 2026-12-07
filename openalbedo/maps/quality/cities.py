"""The test cities: large and middle-sized, on every inhabited continent, rich and poor.

Fixed on purpose: scores from different weeks compare only when the cities are the same.
Add cities at the end; never remove one without saying so in the report.
"""
from __future__ import annotations

from typing import List, NamedTuple


class City(NamedTuple):
    name: str
    continent: str
    lat: float
    lon: float


CITIES: List[City] = [
    # Asia
    City("Bhubaneswar", "Asia", 20.296, 85.825),
    City("Delhi", "Asia", 28.614, 77.209),
    City("Mumbai", "Asia", 19.076, 72.878),
    City("Bengaluru", "Asia", 12.972, 77.595),
    City("Kolkata", "Asia", 22.573, 88.364),
    City("Dhaka", "Asia", 23.811, 90.413),
    City("Karachi", "Asia", 24.861, 67.010),
    City("Kathmandu", "Asia", 27.717, 85.324),
    City("Colombo", "Asia", 6.927, 79.861),
    City("Jakarta", "Asia", -6.200, 106.817),
    City("Manila", "Asia", 14.599, 120.984),
    City("Bangkok", "Asia", 13.756, 100.502),
    City("Hanoi", "Asia", 21.028, 105.854),
    City("Tokyo", "Asia", 35.681, 139.767),
    City("Seoul", "Asia", 37.566, 126.978),
    City("Shanghai", "Asia", 31.230, 121.474),
    City("Tehran", "Asia", 35.689, 51.389),
    City("Riyadh", "Asia", 24.713, 46.675),
    City("Istanbul", "Asia", 41.008, 28.978),
    City("Kabul", "Asia", 34.528, 69.172),
    City("Almaty", "Asia", 43.238, 76.946),
    # Africa
    City("Lagos", "Africa", 6.524, 3.379),
    City("Nairobi", "Africa", -1.286, 36.817),
    City("Cairo", "Africa", 30.044, 31.236),
    City("Addis Ababa", "Africa", 9.030, 38.740),
    City("Kinshasa", "Africa", -4.441, 15.266),
    City("Johannesburg", "Africa", -26.204, 28.047),
    City("Accra", "Africa", 5.604, -0.187),
    City("Dakar", "Africa", 14.716, -17.467),
    City("Casablanca", "Africa", 33.573, -7.590),
    City("Kampala", "Africa", 0.348, 32.582),
    City("Dar es Salaam", "Africa", -6.792, 39.208),
    City("Tripoli", "Africa", 32.887, 13.191),
    # Europe
    City("London", "Europe", 51.507, -0.128),
    City("Paris", "Europe", 48.857, 2.352),
    City("Berlin", "Europe", 52.520, 13.405),
    City("Madrid", "Europe", 40.417, -3.704),
    City("Rome", "Europe", 41.903, 12.496),
    City("Warsaw", "Europe", 52.230, 21.012),
    City("Kyiv", "Europe", 50.450, 30.523),
    City("Stockholm", "Europe", 59.329, 18.069),
    City("Athens", "Europe", 37.984, 23.728),
    # North America
    City("New York", "North America", 40.713, -74.006),
    City("Los Angeles", "North America", 34.052, -118.244),
    City("Chicago", "North America", 41.878, -87.630),
    City("Mexico City", "North America", 19.433, -99.133),
    City("Toronto", "North America", 43.653, -79.383),
    City("Guatemala City", "North America", 14.634, -90.507),
    City("Havana", "North America", 23.113, -82.366),
    # South America
    City("São Paulo", "South America", -23.551, -46.633),
    City("Buenos Aires", "South America", -34.604, -58.382),
    City("Lima", "South America", -12.046, -77.043),
    City("Bogotá", "South America", 4.711, -74.072),
    City("Santiago", "South America", -33.449, -70.669),
    # Oceania
    City("Sydney", "Oceania", -33.869, 151.209),
    City("Auckland", "Oceania", -36.849, 174.763),
    City("Port Moresby", "Oceania", -9.443, 147.180),
]
