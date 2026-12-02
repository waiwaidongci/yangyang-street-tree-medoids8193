"""Input contract for 行道树树池雨后排水巡线."""
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


SLUG = 'yangyang-street-tree-medoids'
TITLE = '行道树树池雨后排水巡线'
METHOD = 'PAM K-medoids 聚类'
TEAM = '青萝街道市政绿化站的六人巡护班，分管六条喷灌养护路段'
WORKFLOW = '上一轮降雨结束后巡护员分两次读树池水位并记录道路桩号。手工表只看十分钟残水，漏掉起始水位与消退速度差异，取全线平均又找不到一只可复测的代表树池，同一路反复往返耗去采样时间。'
DOWNSTREAM = '把典型工况的真实代表树池和超出典型距离的池子交给养护组，按可用停靠点数量分配复测并按路段桩号排列。'
RESOURCE = 'tree-basin-drainage-checks'
SAMPLE_FILE = 'qingluo-tree-basin-rain-K7.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    street_segment: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    chainage_m: float = Field(ge=0, le=8000)
    initial_water_mm: float = Field(ge=0, le=350)
    water_10min_mm: float = Field(ge=0, le=350)
    water_30min_mm: float = Field(ge=0, le=350)
    grate_cover_pct: float = Field(ge=0, le=100)
    gauge_id: str | None = Field(None, min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")


class GaugeOffset(BaseModel):
    """Alternative zero-points a borrowed staff gauge might actually have carried."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    gauge_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    offsets_mm: list[float] = Field(min_length=1, max_length=4)

    @field_validator("offsets_mm")
    @classmethod
    def bounded_and_distinct(cls, values):
        if any(abs(value) > 80 for value in values):
            raise ValueError("A gauge zero-point offset must stay within +/-80 mm of the nominal scale.")
        if len(set(values)) != len(values):
            raise ValueError("Each candidate offset for one gauge must be distinct.")
        return values


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    profile_count: int = Field(3, ge=2, le=6)
    # Readings from the same borrowed gauge share one bias; every candidate combination is a scenario.
    gauges: list[GaugeOffset] = Field(default_factory=list, max_length=12)
    max_scenarios: int = Field(16, ge=1, le=64)

    @model_validator(mode="after")
    def unique_gauges(self):
        names = [gauge.gauge_id for gauge in self.gauges]
        if len(set(names)) != len(names):
            raise ValueError("Each borrowed gauge may appear only once in the uncertainty set.")
        return self


class CalibrationInput(BaseModel):
    """A late staff-gauge correction replacing one candidate offset for a batch."""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    gauge_id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    previous_offset_mm: float = Field(ge=-80, le=80)
    corrected_offset_mm: float = Field(ge=-80, le=80)
    note: str = Field(min_length=4, max_length=400)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
