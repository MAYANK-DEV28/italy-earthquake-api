"""Response models: what the API returns, also used to generate the interactive docs."""

from datetime import date, datetime
from typing import List, Optional

from pydantic import BaseModel


class Earthquake(BaseModel):
    event_id: int
    occurred_at: datetime
    lat: float
    lon: float
    depth_km: float
    mag: float
    mag_type: Optional[str]
    location: Optional[str]


class NearbyEarthquake(Earthquake):
    distance_km: float


class EarthquakePage(BaseModel):
    total: int
    limit: int
    offset: int
    items: List[Earthquake]


class Summary(BaseModel):
    earthquakes: int
    first_event: Optional[datetime]
    last_event: Optional[datetime]
    max_mag: Optional[float]
    average_mag: Optional[float]
    deepest_km: Optional[float]
    deeper_than_70km: int


class MonthlyCount(BaseModel):
    month: date
    earthquakes: int
    max_mag: Optional[float]


class RegionStats(BaseModel):
    region: str
    center_lat: float
    center_lon: float
    radius_km: float
    earthquakes: int
    max_mag: Optional[float]
    median_depth_km: Optional[float]
    deeper_than_70km: int


class GutenbergRichter(BaseModel):
    completeness_magnitude: float
    b_value: float
    standard_error: float
    events_used: int
