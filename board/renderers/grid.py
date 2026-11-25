"""Shape a grid render model for the templates."""

from math import cos, hypot, isfinite, pi, sin, sqrt
from typing import Any

from bgb_engine.base import (CellView, GridEdgeView, GridView, RenderModel,
                             TokenView)

from .colors import (color_for, seat_colors, seat_inks, token_color,
                     token_ink)

VIEW_WIDTH = 1000.0
VIEW_HEIGHT = 700.0
PADDING = 60.0
CONTENT_SIZE = 1000.0
TOKEN_COLUMNS = 2
TOKEN_COLUMN_GAP = 36.0
TOKEN_ROW_TOP = -36.0
TOKEN_ROW_STEP = 36.0
LABEL_Y = 40.0
LABEL_LINE_GAP = 14.0
LABEL_CHAR_WIDTH = 6.0
LABEL_PADDING = 6.0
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
    inks = seat_inks(model)
    if _has_geometry(board):
        return _svg_rows(board, colours, inks)
    return _table_rows(board, colours, inks)


def _has_geometry(board: GridView) -> bool:
    return (board.hexes or bool(board.edges)
            or any(cell.points for cell in board.cells))


def _table_rows(board: GridView, colours: dict[int, str],
                inks: dict[int, str]) -> dict[str, Any]:
    cells = {(cell.column, cell.row): cell for cell in board.cells}
    rows = []
    for row in range(board.rows):
        line = []
        for column in range(board.columns):
            cell = cells.get((column, row))
            line.append({
                'column': column,
                'row': row,
                'column_number': column,
                'row_number': row,
                'label': cell.label if cell else '',
                'kind': cell.kind if cell else 'hidden',
                'tokens': [{'node': token.node,
                            'label': token.label,
                            'owner': token.owner,
                            'count': token.count,
                            'detail': token.detail,
                            'color': token_color(token.color, token.owner,
                                                 colours),
                            'ink': _token_ink(token, inks)}
                           for token in cell.tokens] if cell else [],
            })
        rows.append(line)
    return {'mode': 'table', 'columns': board.columns, 'rows': board.rows,
            'hexes': board.hexes,
            'column_numbers': list(range(board.columns)),
            'cells': rows}


def _svg_rows(board: GridView, colours: dict[int, str],
              inks: dict[int, str]) -> dict[str, Any]:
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
            'column_number': cell.column,
            'row_number': cell.row,
            'label': cell.label,
            'kind': cell.kind,
            'points': _format_points(points),
            'x': round(centre[0], 2),
            'y': round(centre[1], 2),
            'label_y': round(centre[1] + LABEL_Y, 2),
            'label_lines': _label_lines(cell.label, points, centre),
            'hide_label': len(cell.tokens) > 4,
            'tokens': _token_rows(cell.tokens, centre, colours, inks),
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


def _label_lines(label: str, points: tuple[Point, ...],
                 centre: Point) -> list[dict[str, Any]]:
    """Split a label at a word boundary when one line would cross the cell."""
    text = label.strip()
    if not text:
        return []
    y = centre[1] + LABEL_Y
    if _text_width(text) <= _polygon_width(points, y) - LABEL_PADDING:
        return [{'text': text, 'y': round(y, 2)}]
    words = text.split()
    if len(words) < 2:
        return [{'text': text, 'y': round(y, 2)}]
    first_y = y - LABEL_LINE_GAP / 2
    second_y = y + LABEL_LINE_GAP / 2
    available = min(_polygon_width(points, first_y),
                    _polygon_width(points, second_y)) - LABEL_PADDING
    splits = [(' '.join(words[:index]), ' '.join(words[index:]))
              for index in range(1, len(words))]
    first, second = min(
        splits, key=lambda pair: max(_text_width(pair[0]),
                                     _text_width(pair[1])))
    if max(_text_width(first), _text_width(second)) > available:
        return [{'text': text, 'y': round(y, 2)}]
    return [{'text': first, 'y': round(first_y, 2)},
            {'text': second, 'y': round(second_y, 2)}]


def _text_width(text: str) -> float:
    return len(text) * LABEL_CHAR_WIDTH


def _polygon_width(points: tuple[Point, ...], y: float) -> float:
    crossings = []
    for index, (x1, y1) in enumerate(points):
        x2, y2 = points[(index + 1) % len(points)]
        if y1 == y2 or not min(y1, y2) <= y <= max(y1, y2):
            continue
        crossings.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    return max(crossings) - min(crossings) if len(crossings) > 1 else 0.0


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
                centre: Point, colours: dict[int, str],
                inks: dict[int, str]) -> list[dict[str, Any]]:
    result = []
    for index, token in enumerate(tokens):
        offset_x, offset_y = _offset(index, len(tokens))
        x = round(centre[0] + offset_x, 2)
        y = round(centre[1] + offset_y, 2)
        count_x, count_y, count_anchor = _count_position(x, y, offset_x)
        result.append({
            'node': token.node,
            'label': token.label,
            'owner': token.owner,
            'count': token.count,
            'detail': token.detail,
            'color': token_color(token.color, token.owner, colours),
            'ink': _token_ink(token, inks),
            'x': x,
            'y': y,
            'count_x': count_x,
            'count_y': count_y,
            'count_anchor': count_anchor,
        })
    return result


def _count_position(x: float, y: float, offset_x: float
                    ) -> tuple[float, float, str]:
    if offset_x < 0:
        return round(x - 18, 2), y, 'end'
    return round(x + 18, 2), y, 'start'


def _token_ink(token: TokenView, inks: dict[int, str]) -> str:
    if token.color:
        return token_ink(token.color)
    return inks.get(token.owner if token.owner is not None else -1, '#fff')


def _offset(index: int, count: int) -> tuple[float, float]:
    row, column = divmod(index, TOKEN_COLUMNS)
    in_row = min(TOKEN_COLUMNS, count - row * TOKEN_COLUMNS)
    x = (column - (in_row - 1) / 2) * TOKEN_COLUMN_GAP
    return x, TOKEN_ROW_TOP + row * TOKEN_ROW_STEP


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
