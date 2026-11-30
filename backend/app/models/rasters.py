from typing import Literal, Optional

from pydantic import BaseModel, Field

RasterStatus = Literal["ready", "unsupported", "error"]
RasterDetailStatus = Literal["ready", "unsupported"]
RasterKind = Literal["rgb", "rgba", "scalar", "palette", "multiband", "unknown"]
RasterSource = Literal["original", "optimized"]

ErrorCode = Literal[
    "RASTER_NOT_FOUND",
    "UNSUPPORTED_RASTER",
    "INVALID_TILE",
    "INVALID_STYLE",
    "STALE_REVISION",
    "BUSY",
    "READ_FAILED",
    "INTERNAL",
]


class ErrorDetail(BaseModel):
    code: ErrorCode
    message: str = Field(min_length=1)


class ErrorResponse(BaseModel):
    error: ErrorDetail


class BandInfo(BaseModel):
    index: int = Field(ge=1)
    dtype: Optional[str] = None
    color_interp: Optional[str] = None
    description: Optional[str] = None
    nodata: Optional[float] = None
    unit: Optional[str] = None
    stretch: Optional[list[float]] = Field(default=None, min_length=2, max_length=2)


class RasterSummary(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    status: RasterStatus
    kind: Optional[RasterKind] = None
    size_bytes: Optional[int] = Field(default=None, ge=0)
    bounds_wgs84: Optional[list[float]] = Field(default=None, min_length=4, max_length=4)
    revision: Optional[str] = None
    default_style_id: Optional[str] = None
    error: Optional[ErrorDetail] = None


class RasterListResponse(BaseModel):
    items: list[RasterSummary]


class RasterDetails(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    status: RasterDetailStatus
    kind: Optional[RasterKind] = None
    size_bytes: Optional[int] = Field(default=None, ge=0)
    width: Optional[int] = Field(default=None, ge=1)
    height: Optional[int] = Field(default=None, ge=1)
    band_count: Optional[int] = Field(default=None, ge=0)
    crs: Optional[str] = None
    bounds_wgs84: Optional[list[float]] = Field(default=None, min_length=4, max_length=4)
    bands: Optional[list[BandInfo]] = None
    is_tiled: Optional[bool] = None
    block_shapes: Optional[list[list[int]]] = None
    overviews: Optional[list[int]] = None
    compression: Optional[str] = None
    is_cog: Optional[bool] = None
    source: Optional[RasterSource] = None
    revision: Optional[str] = None
    min_zoom: Optional[int] = Field(default=None, ge=0, le=22)
    max_zoom: Optional[int] = Field(default=None, ge=0, le=22)
    default_style_id: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    error: Optional[ErrorDetail] = None

StyleMode = Literal["rgb", "gray", "color", "palette"]
ColormapName = Literal["viridis", "terrain", "inferno"]


class StyleLegend(BaseModel):
    min: float
    max: float
    unit: Optional[str] = None


class StyleItem(BaseModel):
    id: str = Field(min_length=1)
    label: str = Field(min_length=1)
    mode: StyleMode
    bands: list[int] = Field(min_length=1, max_length=3)
    stretch: Optional[list[list[float]]] = None
    colormap: Optional[ColormapName] = None
    legend: Optional[StyleLegend] = None


class RasterStylesResponse(BaseModel):
    default_style_id: Optional[str] = None
    items: list[StyleItem] = Field(default_factory=list)
    allow_custom_bands: bool
    revision: str