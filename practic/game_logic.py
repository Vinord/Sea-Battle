# game_logic.py (или внутри main.py)
import random
from typing import Dict, List, Optional, Tuple

from models import ( # Теперь импортируем из models.py
    Coordinate, ShipPlacement, PlayerBoard, GameState, ShotResult, CellState, ShipType, SHIP_SIZES,
    GameInfo, ShotRequest, ShotResponse, WebSocketMessage)

class Ship:
    def __init__(self, ship_type: ShipType, start_coordinate: Coordinate, orientation: str):
        self.ship_type = ship_type
        self.size = SHIP_SIZES[ship_type]
        self.start_coordinate = start_coordinate
        self.orientation = orientation
        self.hits = 0
        self.coordinates: List[Coordinate] = self._generate_coordinates()

    def _generate_coordinates(self) -> List[Coordinate]:
        coords = []
        for i in range(self.size):
            x = self.start_coordinate.x
            y = self.start_coordinate.y
            if self.orientation == "horizontal":
                x += i
            else:  # vertical
                y += i
            coords.append(Coordinate(x=x, y=y))
        return coords

    def is_hit(self, coord: Coordinate) -> bool:
        return coord in self.coordinates

    def take_hit(self) -> None:
        self.hits += 1

    def is_sunk(self) -> bool:
        return self.hits == self.size


class Player:
    def __init__(self, player_id: str):
        self.player_id = player_id
        self.board: PlayerBoard = PlayerBoard(grid=[["empty"] * 10 for _ in range(10)])
        self.ships: List[Ship] = []
        self.placed_ships: Dict[ShipType, bool] = {st: False for st in
                                                   SHIP_SIZES.keys()}  # Чтобы убедиться, что все корабли размещены

    def place_ship(self, ship_placement: ShipPlacement) -> bool:
        # Проверка валидности размещения (границы, пересечения)
        ship = Ship(ship_placement.ship_type, ship_placement.start_coordinate, ship_placement.orientation)

        # Проверка границ поля
        for coord in ship.coordinates:
            if not (0 <= coord.x < 10 and 0 <= coord.y < 10):
                return False  # Корабль выходит за пределы поля

        # Проверка на пересечение с другими кораблями и соседними клетками
        for coord in ship.coordinates:
            for dx in [-1, 0, 1]:
                for dy in [-1, 0, 1]:
                    check_x, check_y = coord.x + dx, coord.y + dy
                    if 0 <= check_x < 10 and 0 <= check_y < 10:
                        if self.board.grid[check_y][check_x] == "ship":
                            return False  # Пересечение с другим кораблем или соседней клеткой

        # Размещение корабля
        for coord in ship.coordinates:
            self.board.grid[coord.y][coord.x] = "ship"

        self.ships.append(ship)
        self.placed_ships[ship_placement.ship_type] = True
        return True

    def receive_shot(self, coord: Coordinate) -> ShotResult:
        if not (0 <= coord.x < 10 and 0 <= coord.y < 10):
            return "miss"  # Выстрел за пределы поля

        cell = self.board.grid[coord.y][coord.x]

        if cell == "hit" or cell == "miss":
            return cell  # Клетка уже была атакована

        for ship in self.ships:
            if ship.is_hit(coord):
                ship.take_hit()
                self.board.grid[coord.y][coord.x] = "hit"
                if ship.is_sunk():
                    return "sunk"
                return "hit"

        self.board.grid[coord.y][coord.x] = "miss"
        return "miss"

    def has_all_ships_placed(self) -> bool:
        return all(self.placed_ships.values())


class Game:
    def __init__(self, game_id: str, player1_id: str):
        self.game_id = game_id
        self.players: Dict[str, Player] = {player1_id: Player(player1_id)}
        self.player1_id = player1_id
        self.player2_id: Optional[str] = None
        self.current_turn: Optional[str] = None  # ID игрока, чей сейчас ход
        self.state: GameState = GameState(game_id=game_id, player1_id=player1_id)

    def add_player(self, player_id: str) -> bool:
        if self.player2_id is not None:
            return False  # Игра уже полная
        self.players[player_id] = Player(player_id)
        self.player2_id = player_id
        self.state.player2_id = player_id
        return True

    def start_game(self) -> None:
        if self.player2_id is None:
            raise ValueError("Cannot start game, player 2 not joined.")
        # Можно добавить случайное определение, кто ходит первым
        self.current_turn = self.player1_id
        self.state.current_turn = self.player1_id
        self.state.status = "playing"

    def make_shot(self, shooter_id: str, coord: Coordinate) -> Tuple[ShotResponse, Dict[str, WebSocketMessage]]:
        if shooter_id not in self.players:
            raise ValueError("Invalid player ID.")
        if self.state.status != "playing":
            raise ValueError("Game is not in playing state.")
        if self.current_turn != shooter_id:
            raise ValueError("It's not your turn.")

        opponent_id = self.player2_id if shooter_id == self.player1_id else self.player1_id
        opponent_player = self.players[opponent_id]

        result = opponent_player.receive_shot(coord)

        # Обновление состояния поля противника, видимого игроку
        if shooter_id == self.player1_id:
            self.state.player2_board.grid[coord.y][coord.x] = "hit" if result != "miss" else "miss"
        else:
            self.state.player1_board.grid[coord.y][coord.x] = "hit" if result != "miss" else "miss"

        shot_response = ShotResponse(coordinate=coord, result=result)
        messages = {}

        # Проверка на конец игры
        if all(ship.is_sunk() for ship in opponent_player.ships):
            self.state.status = "finished"
            self.state.winner = shooter_id
            shot_response.game_over = True
            messages[shooter_id] = WebSocketMessage(type="game_over", payload={"winner": shooter_id})
            messages[opponent_id] = WebSocketMessage(type="game_over", payload={"winner": shooter_id})
            return shot_response, messages

        # Смена хода
        self.current_turn = opponent_id
        self.state.current_turn = opponent_id

        # Сообщения для WebSocket
        messages[shooter_id] = WebSocketMessage(type="shot_result",
                                                payload={"coordinate": coord.model_dump(), "result": result})
        messages[opponent_id] = WebSocketMessage(type="opponent_shot",
                                                 payload={"coordinate": coord.model_dump(), "result": result,
                                                          "your_turn": True})  # Когда противник стреляет, теперь наш ход
        return shot_response, messages

    def get_player_state(self, player_id: str) -> GameState:
        # Возвращает состояние игры, адаптированное для игрока
        if player_id not in self.players:
            raise ValueError("Invalid player ID.")

        if player_id == self.player1_id:
            current_player_board = self.players[self.player1_id].board
            opponent_visible_board = self.players[
                self.player2_id].board if self.player2_id else None  # Здесь нужно более тонко настроить, что именно видно
            # На практике, здесь мы должны создать копию поля противника и заполнить только результатами выстрелов
            opponent_visible_grid = [["empty"] * 10 for _ in range(10)]
            if opponent_visible_board:
                for y in range(10):
                    for x in range(10):
                        cell = opponent_visible_board.grid[y][x]
                        if cell == "hit" or cell == "miss":
                            opponent_visible_grid[y][x] = cell
            self.state.player2_board = PlayerBoard(grid=opponent_visible_grid)
            self.state.player1_board = current_player_board  # Свое поле всегда видно
        else:  # player2
            current_player_board = self.players[self.player2_id].board
            opponent_visible_board = self.players[
                self.player1_id].board  # Аналогично, нужна "скрытая" версия поля противника
            opponent_visible_grid = [["empty"] * 10 for _ in range(10)]
            for y in range(10):
                for x in range(10):
                    cell = opponent_visible_board.grid[y][x]
                    if cell == "hit" or cell == "miss":
                        opponent_visible_grid[y][x] = cell
            self.state.player1_board = PlayerBoard(grid=opponent_visible_grid)
            self.state.player2_board = current_player_board

        return self.state
