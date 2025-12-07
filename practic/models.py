from pydantic import BaseModel
from typing import List, Literal, Dict, Optional

# Типы выстрелов
ShotResult = Literal["miss", "hit", "sunk"]
# Состояние клетки
CellState = Literal["empty", "ship", "hit", "miss"]
# Типы кораблей
ShipType = Literal["carrier", "battleship", "cruiser", "destroyer", "submarine"]
# Размер кораблей (например, Carrier - 5 палуб, Battleship - 4 и т.д.)
SHIP_SIZES = {
    "carrier": 5,
    "battleship": 4,
    "cruiser": 3,
    "destroyer": 2,
    "submarine": 1,
}

class Coordinate(BaseModel):
    x: int
    y: int

class ShipPlacement(BaseModel):
    ship_type: ShipType
    start_coordinate: Coordinate
    orientation: Literal["horizontal", "vertical"] # "horizontal" или "vertical"

class PlayerBoard(BaseModel):
    grid: List[List[CellState]]

class GameState(BaseModel):
    game_id: str
    player1_id: str
    player2_id: Optional[str] = None
    player1_board: Optional[PlayerBoard] = None
    player2_board: Optional[PlayerBoard] = None # Поле противника, видимое игроку
    current_turn: Optional[str] = None # player1_id или player2_id
    status: Literal["waiting_for_player", "placing_ships", "playing", "finished"] = "waiting_for_player"
    winner: Optional[str] = None

class ShotRequest(BaseModel):
    coordinate: Coordinate

class ShotResponse(BaseModel):
    coordinate: Coordinate
    result: ShotResult
    sunk_ship_id: Optional[str] = None # ID потопленного корабля (если был)
    game_over: bool = False

class GameInfo(BaseModel):
    game_id: str
    opponent_id: Optional[str] = None

class WebSocketMessage(BaseModel):
    type: str # "turn_info", "shot_result", "opponent_shot", "game_over", "notification", "your_turn", "opponent_turn"
    payload: Dict