"""Modular Vision, Raycasting, Environment Occlusion, and Fog-of-War package.

Public exports remain 100% compatible with the original map_canvas.vision module:
- state.py:       Player vision radius, Vision state, explored memory
- raycast.py:     Pure 2D raycasting engine (360° vision & directional flashlight cones)
- environment.py: Building/door/window/fence wall occlusion & fog culling
- renderer.py:    Scene vision pipeline & Fog/Light foreground overlay rendering
"""
from map_canvas.vision.state import (
    Vision,
    vision_range_ft,
    normalize_polygon_cw,
    poly_path,
    reset_explored,
    record_explored,
)
from map_canvas.vision.raycast import (
    segs_near,
    visibility_polygon,
    visibility_cone_polygon,
)
from map_canvas.vision.environment import (
    _carve_openings_from_edge,
    wall_segments,
    gather_environment_walls,
    owner_shape,
    hidden_in_fog,
)
from map_canvas.vision.renderer import (
    update_vision,
    ring,
    draw_overlay,
    draw_overlay_for_rect,
)

__all__ = [
    "Vision",
    "vision_range_ft",
    "normalize_polygon_cw",
    "poly_path",
    "reset_explored",
    "record_explored",
    "segs_near",
    "visibility_polygon",
    "visibility_cone_polygon",
    "_carve_openings_from_edge",
    "wall_segments",
    "gather_environment_walls",
    "owner_shape",
    "hidden_in_fog",
    "update_vision",
    "ring",
    "draw_overlay",
    "draw_overlay_for_rect",
]
