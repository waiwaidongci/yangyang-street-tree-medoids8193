"""Input contract for 行道树树池雨后排水巡线."""
from pydantic import BaseModel, ConfigDict, Field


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


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    profile_count: int = Field(3, ge=2, le=6)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
