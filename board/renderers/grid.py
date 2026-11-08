"""Shape a grid render model for the templates."""

from math import cos, hypot, isfinite, pi, sin, sqrt
from typing import Any

from bgb_engine.base import (CellView, GridEdgeView, GridView, RenderModel,
                             TokenView)

from .colors import color_for, seat_colors

VIEW_WIDTH = 1000.0
VIEW_HEIGHT = 700.0
PADDING = 60.0
CONTENT_SIZE = 1000.0
TOKEN_RADIUS = 22.0
LANE_GAP = 5.0
LANE_SIDE_GAP = 4.0
VIEW_BOX = f'0 0 {int(VIEW_WIDTH)} {int(VIEW_HEIGHT)}'
Point = tuple[float, float]
CellKey = tuple[int, int]


def rows(model: RenderModel) -> dict[str, Any] | None:
    """Return a table or an SVG grid, or None without a grid board."""
    board = model.board
    if not isinstance(board, GridView):
        return None
    colours = seat_colors(model)
    if _has_geometry(board):
        return _svg_rows(board, colours)
    return _table_rows(board, colours)


def _has_geometry(board: GridView) -> bool:
    return (board.hexes or bool(board.edges)
            or any(cell.points for cell in board.cells))


def _table_rows(board: GridView,
                colours: dict[int, str]) -> dict[str, Any]:
    cells = {(cell.column, cell.row): cell for cell in board.cells}
    rows = []
    for row in range(board.rows):
        line = []
        for column in range(board.columns):
            cell = cells.get((column, row))
            line.append({
                'column': column,
                'row': row,
                'column_number': column + 1,
                'row_number': row + 1,
                'label': cell.label if cell else '',
                'kind': cell.kind if cell else 'hidden',
                'tokens': [{'node': token.node,
                            'label': token.label,
                            'owner': token.owner,
                            'count': token.count,
                            'detail': token.detail,
                            'color': color_for(colours, token.owner)}
                           for token in cell.tokens] if cell else [],
            })
        rows.append(line)
    return {'mode': 'table', 'columns': board.columns, 'rows': board.rows,
            'hexes': board.hexes,
            'column_numbers': list(range(1, board.columns + 1)),
            'cells': rows}


def _svg_rows(board: GridView,
              colours: dict[int, str] | None = None) -> dict[str, Any]:
    cells = sorted(board.cells, key=lambda cell: (cell.row, cell.column))
    cell_points = {(cell.column, cell.row): _cell_points(
        cell, board.hexes, board.hex_orientation) for cell in cells}
    edges = []
    for edge in board.edges:
        points = _edge_points(edge, cell_points)
        if points:
            edges.append((edge, points))

    all_points = [point for points in cell_points.values()
                  for point in points]
    all_points.extend(point for _edge, points in edges for point in points)
    if not all_points:
        return {'mode': 'svg', 'view_box': VIEW_BOX, 'columns': board.columns,
                'rows': board.rows, 'hexes': board.hexes,
                'cells': [], 'edges': []}

    normalise, view_box = _normalizer(all_points)
    cell_rows = []
    for cell in cells:
        points = tuple(normalise(point)
                       for point in cell_points[(cell.column, cell.row)])
        centre = _centroid(points)
        cell_rows.append({
            'column': cell.column,
            'row': cell.row,
            'column_number': cell.column + 1,
            'row_number': cell.row + 1,
            'label': cell.label,
            'kind': cell.kind,
            'points': _format_points(points),
            'x': round(centre[0], 2),
            'y': round(centre[1], 2),
            'label_y': round(centre[1] + 18, 2),
            'tokens': _token_rows(cell.tokens, centre, colours),
        })

    edge_rows = []
    for edge, points in edges:
        points = tuple(normalise(point) for point in points)
        label_x, label_y = _midpoint(points)
        source_centre = (None if edge.source is None else
                         _centroid(cell_points[edge.source]))
        target_centre = (None if edge.target is None else
                         _centroid(cell_points[edge.target]))
        edge_rows.append({
            'source': edge.source,
            'target': edge.target,
            'kind': edge.kind,
            'label': edge.label,
            'label_x': round(label_x, 2),
            'label_y': round(label_y, 2),
            'owners': list(edge.owners),
            'lanes': _lanes(points, edge.owners, edge.sides,
                            source_centre, target_centre, colours),
        })

    return {'mode': 'svg', 'view_box': view_box, 'columns': board.columns,
            'rows': board.rows, 'hexes': board.hexes,
            'cells': cell_rows, 'edges': edge_rows}


def _cell_points(cell: CellView, hexes: bool,
                 orientation: str = 'flat') -> tuple[Point, ...]:
    if cell.points:
        return tuple((float(x), float(y)) for x, y in cell.points)
    if hexes:
        return _hex_points(cell.column, cell.row, orientation)
    return _square_points(cell.column, cell.row)


def _hex_points(column: int, row: int,
                orientation: str = 'flat') -> tuple[Point, ...]:
    """Return a regular hexagon in layout units."""
    if orientation == 'pointy':
        width = sqrt(3.0)
        centre_x = column * width + (row % 2) * width / 2
        centre_y = row * 1.5
        angles = (-pi / 2 + i * pi / 3 for i in range(6))
    else:
        centre_x = column * 1.5
        centre_y = row * sqrt(3.0) / 2
        angles = (i * pi / 3 for i in range(6))
    return tuple((centre_x + cos(angle), centre_y + sin(angle))
                 for angle in angles)


def _square_points(column: int, row: int) -> tuple[Point, ...]:
    return ((column - .5, row - .5), (column + .5, row - .5),
            (column + .5, row + .5), (column - .5, row + .5))


def _edge_points(edge: GridEdgeView,
                 cells: dict[CellKey, tuple[Point, ...]]) -> tuple[Point, ...]:
    if edge.points:
        return tuple((float(x), float(y)) for x, y in edge.points)
    if edge.source is None or edge.target is None:
        return ()
    source = cells.get(edge.source)
    target = cells.get(edge.target)
    if source is None or target is None:
        return ()
    target_keys = {_point_key(point) for point in target}
    return tuple(point for point in source
                 if _point_key(point) in target_keys)


def _point_key(point: Point) -> tuple[float, float]:
    return (round(point[0], 6), round(point[1], 6))


def _normalizer(points: list[Point]) -> tuple[Any, str]:
    xs = [point[0] for point in points if all(map(isfinite, point))]
    ys = [point[1] for point in points if all(map(isfinite, point))]
    if not xs or not ys:
        return (lambda point: (0.0, 0.0), VIEW_BOX)
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    width = max_x - min_x
    height = max_y - min_y
    scale = CONTENT_SIZE / max(width, height) if max(width, height) else 1.0

    def normalise(point: Point) -> Point:
        return (round(PADDING + (point[0] - min_x) * scale, 2),
                round(PADDING + (point[1] - min_y) * scale, 2))

    view_box = (f'0 0 {width * scale + 2 * PADDING:.2f} '
                f'{height * scale + 2 * PADDING:.2f}')
    return normalise, view_box


def _centroid(points: tuple[Point, ...]) -> Point:
    if not points:
        return 0.0, 0.0
    area = 0.0
    x = 0.0
    y = 0.0
    for index, (x1, y1) in enumerate(points):
        x2, y2 = points[(index + 1) % len(points)]
        cross = x1 * y2 - x2 * y1
        area += cross
        x += (x1 + x2) * cross
        y += (y1 + y2) * cross
    if abs(area) < 1e-9:
        return (sum(point[0] for point in points) / len(points),
                sum(point[1] for point in points) / len(points))
    area *= 3
    return x / area, y / area


def _token_rows(tokens: tuple[TokenView, ...],
                centre: Point,
                colours: dict[int, str] | None = None) -> list[dict[str, Any]]:
    result = []
    for index, token in enumerate(tokens):
        offset_x, offset_y = _offset(index, len(tokens))
        result.append({
            'node': token.node,
            'label': token.label,
            'owner': token.owner,
            'count': token.count,
            'detail': token.detail,
            'color': color_for(colours or {}, token.owner),
            'x': round(centre[0] + offset_x, 2),
            'y': round(centre[1] + offset_y, 2),
        })
    return result


def _offset(index: int, count: int) -> tuple[float, float]:
    if count == 1:
        return 0.0, -TOKEN_RADIUS
    angle = 2 * pi * index / count - pi / 2
    return cos(angle) * TOKEN_RADIUS, sin(angle) * TOKEN_RADIUS


def _lanes(points: tuple[Point, ...], owners: tuple[int, ...],
           sides: tuple[str, ...] = (),
           source: Point | None = None,
           target: Point | None = None,
           colours: dict[int, str] | None = None) -> list[dict[str, Any]]:
    if not owners:
        return [{'owner': None, 'points': _format_points(points)}]
    lanes = []
    for index, owner in enumerate(owners):
        side = sides[index] if index < len(sides) else ''
        lane = _side_points(points, side, source, target)
        offset = (index - (len(owners) - 1) / 2) * LANE_GAP
        lanes.append({'owner': owner,
                      'color': color_for(colours or {}, owner),
                      'points': _format_points(_offset_points(lane, offset))})
    return lanes


def _side_points(points: tuple[Point, ...], side: str,
                 source: Point | None, target: Point | None
                 ) -> tuple[Point, ...]:
    if source is None or target is None or side not in ('source', 'target'):
        return points
    x1, y1 = source
    x2, y2 = target
    dx, dy = x1 - x2, y1 - y2
    length = hypot(dx, dy)
    if not length:
        return points
    direction = 1 if side == 'source' else -1
    shift = direction * LANE_SIDE_GAP
    return tuple((x + dx / length * shift, y + dy / length * shift)
                 for x, y in points)


def _offset_points(points: tuple[Point, ...], distance: float) -> tuple[Point, ...]:
    if len(points) < 2 or not distance:
        return points
    dx = points[-1][0] - points[0][0]
    dy = points[-1][1] - points[0][1]
    length = hypot(dx, dy)
    if not length:
        return points
    nx, ny = -dy / length, dx / length
    return tuple((x + nx * distance, y + ny * distance) for x, y in points)


def _midpoint(points: tuple[Point, ...]) -> Point:
    if not points:
        return 0.0, 0.0
    if len(points) == 1:
        return points[0]
    lengths = [hypot(b[0] - a[0], b[1] - a[1])
               for a, b in zip(points, points[1:])]
    remaining = sum(lengths) / 2
    for index, length in enumerate(lengths):
        if remaining <= length or index == len(lengths) - 1:
            start, end = points[index], points[index + 1]
            ratio = remaining / length if length else 0
            return (start[0] + (end[0] - start[0]) * ratio,
                    start[1] + (end[1] - start[1]) * ratio)
        remaining -= length
    return points[-1]


def _format_points(points: tuple[Point, ...]) -> str:
    return ' '.join(f'{x:.2f},{y:.2f}' for x, y in points)
