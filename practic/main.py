# main.py
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import HTMLResponse
import random
from typing import Dict, List, Optional
from models import ( # Теперь импортируем из models.py
    Coordinate, ShipPlacement, PlayerBoard, GameState, ShotResult, CellState, ShipType, SHIP_SIZES,
    GameInfo, ShotRequest, ShotResponse, WebSocketMessage)
from game_logic import Game, Player, Ship  # Импортируем из game_logic.py


app = FastAPI()

# Хранилище игр. В реальном приложении лучше использовать базу данных.
# Ключ - game_id, значение - объект Game
games: Dict[str, Game] = {}
# Для WebSocket: ключ - player_id, значение - WebSocket connection
# Это упрощенное управление. В продакшене нужно будет более сложное.
active_websockets: Dict[str, WebSocket] = {}


@app.get("/")
async def read_root():
    return {"message": "Sea Battle API"}


@app.post("/create_game", response_model=GameInfo)
async def create_game(player_id: str):
    game_id = f"game_{random.randint(1000, 9999)}"  # Простой генератор ID
    if game_id in games:
        return await create_game(player_id)  # Повторить, если ID занят

    game = Game(game_id=game_id, player1_id=player_id)
    games[game_id] = game
    return GameInfo(game_id=game_id, opponent_id=None)  # Пока нет противника


@app.post("/join_game", response_model=GameInfo)
async def join_game(game_id: str, player_id: str):
    if game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")

    game = games[game_id]
    if game.player2_id is not None:
        raise HTTPException(status_code=400, detail="Game is already full")

    if player_id in game.players:
        raise HTTPException(status_code=400, detail="Player ID already in this game")

    success = game.add_player(player_id)
    if not success:
        raise HTTPException(status_code=500, detail="Failed to add player to game")

    # Инициализация видимых полей для обоих игроков
    game.state.player1_board = PlayerBoard(grid=[["empty"] * 10 for _ in range(10)])
    game.state.player2_board = PlayerBoard(grid=[["empty"] * 10 for _ in range(10)])

    return GameInfo(game_id=game_id, opponent_id=game.player1_id)  # Отвечаем, кто противник


@app.post("/place_ships/{game_id}")
async def place_ships(game_id: str, player_id: str, ships: List[ShipPlacement]):
    if game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")

    game = games[game_id]
    if player_id not in game.players:
        raise HTTPException(status_code=403, detail="Player not in this game")

    player = game.players[player_id]

    # Сбрасываем предыдущее размещение, если оно было
    player.ships = []
    player.placed_ships = {st: False for st in SHIP_SIZES.keys()}
    player.board = PlayerBoard(grid=[["empty"] * 10 for _ in range(10)])  # Сбрасываем поле

    for ship_placement in ships:
        if not player.place_ship(ship_placement):
            raise HTTPException(status_code=400, detail=f"Invalid ship placement for {ship_placement.ship_type}")

    # Проверка, что все корабли размещены
    if not player.has_all_ships_placed():
        raise HTTPException(status_code=400, detail="Not all required ships have been placed.")

    # Обновляем видимые поля в состоянии игры
    if player_id == game.player1_id:
        # Копируем свое поле, чтобы игрок видел свои корабли
        game.state.player1_board = PlayerBoard(grid=[row[:] for row in player.board.grid])
    else:
        game.state.player2_board = PlayerBoard(grid=[row[:] for row in player.board.grid])

    # Если оба игрока разместили корабли, начинаем игру
    if game.player1_id in game.players and game.player2_id in game.players and \
            game.players[game.player1_id].has_all_ships_placed() and game.players[
        game.player2_id].has_all_ships_placed():
        game.start_game()
        # Уведомляем обоих игроков о начале игры и чьем ходе
        await notify_players(game.game_id, f"Game started. It's {game.current_turn}'s turn.")
        if game.current_turn == game.player1_id:
            await send_websocket_message(game.player1_id,
                                         WebSocketMessage(type="your_turn", payload={"opponent_id": game.player2_id}))
            await send_websocket_message(game.player2_id, WebSocketMessage(type="opponent_turn",
                                                                           payload={"opponent_id": game.player1_id}))
        else:  # Если ход первого игрока (например, при случайном выборе)
            await send_websocket_message(game.player2_id,
                                         WebSocketMessage(type="your_turn", payload={"opponent_id": game.player1_id}))
            await send_websocket_message(game.player1_id, WebSocketMessage(type="opponent_turn",
                                                                           payload={"opponent_id": game.player2_id}))

    return {"message": "Ships placed successfully"}


@app.post("/make_shot/{game_id}", response_model=ShotResponse)
async def make_shot(game_id: str, player_id: str, shot: ShotRequest):
    if game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")

    game = games[game_id]

    try:
        shot_response, messages = game.make_shot(player_id, shot.coordinate)

        # Обновляем видимое состояние игрового поля
        shooter_id = player_id
        opponent_id = game.player2_id if shooter_id == game.player1_id else game.player1_id

        if shooter_id == game.player1_id:
            # Обновляем поле противника, которое видит игрок 1
            if shot.coordinate.y < len(game.state.player2_board.grid) and shot.coordinate.x < len(
                    game.state.player2_board.grid[0]):
                game.state.player2_board.grid[shot.coordinate.y][
                    shot.coordinate.x] = "hit" if shot_response.result != "miss" else "miss"
        else:  # shooter_id == game.player2_id
            # Обновляем поле противника, которое видит игрок 2
            if shot.coordinate.y < len(game.state.player1_board.grid) and shot.coordinate.x < len(
                    game.state.player1_board.grid[0]):
                game.state.player1_board.grid[shot.coordinate.y][
                    shot.coordinate.x] = "hit" if shot_response.result != "miss" else "miss"

        # Отправляем сообщения через WebSocket
        for recipient_id, message in messages.items():
            await send_websocket_message(recipient_id, message)

        if shot_response.game_over:
            # Удаляем игру из списка активных после завершения
            del games[game_id]
            return shot_response

        return shot_response

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")


@app.get("/game_state/{game_id}", response_model=GameState)
async def get_game_state(game_id: str, player_id: str):
    if game_id not in games:
        raise HTTPException(status_code=404, detail="Game not found")

    game = games[game_id]
    if player_id not in game.players:
        raise HTTPException(status_code=403, detail="Player not in this game")

    # Возвращаем адаптированное состояние игры для конкретного игрока
    return game.get_player_state(player_id)


@app.websocket("/ws/{player_id}")
async def websocket_endpoint(websocket: WebSocket, player_id: str):
    await websocket.accept()
    active_websockets[player_id] = websocket
    print(f"WebSocket connection established for player: {player_id}")

    try:
        while True:
            data = await websocket.receive_text()
            # Здесь можно обрабатывать входящие WebSocket сообщения, если они нужны
            # Например, клиент может присылать подтверждение получения сообщения
            print(f"Received message from {player_id}: {data}")
            # await websocket.send_text(f"Message received by server: {data}")
    except WebSocketDisconnect:
        del active_websockets[player_id]
        print(f"WebSocket connection closed for player: {player_id}")
    except Exception as e:
        print(f"Error in WebSocket for {player_id}: {e}")
        if player_id in active_websockets:
            del active_websockets[player_id]


async def send_websocket_message(player_id: str, message: WebSocketMessage):
    if player_id in active_websockets:
        try:
            await active_websockets[player_id].send_json(message.model_dump())
            print(f"Sent WebSocket message to {player_id}: {message.model_dump()}")
        except Exception as e:
            print(f"Failed to send WebSocket message to {player_id}: {e}")
            # Можно удалить соединение, если оно стало неактивным
            if player_id in active_websockets:
                del active_websockets[player_id]
    else:
        print(f"No active WebSocket for player: {player_id}")


async def notify_players(game_id: str, notification: str):
    if game_id in games:
        game = games[game_id]
        if game.player1_id in active_websockets:
            await send_websocket_message(game.player1_id,
                                         WebSocketMessage(type="notification", payload={"message": notification}))
        if game.player2_id and game.player2_id in active_websockets:
            await send_websocket_message(game.player2_id,
                                         WebSocketMessage(type="notification", payload={"message": notification}))

# Команда для запуска: uvicorn main:app --reload