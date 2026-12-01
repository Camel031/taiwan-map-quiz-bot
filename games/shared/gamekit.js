// Helpers shared by the shell page and the game pages. Classic script: sets window.GameKit.
//
// Game page contract. The shell (games/shell/shell.js) loads every game in an iframe and
// talks to it only through window.gameApi. A game page must provide:
//
//   window.gameApi = { key, ready, guess, setActive, setDiscordStatus }
//
//   - Set window.gameApi synchronously while the page script runs, not after the data has
//     loaded: the shell looks for it as soon as the frame fires its load event. A page that
//     reloads itself creates a new gameApi, and the shell picks that one up.
//   - key: the game's key, equal to its entry in games/shell/games.json (also the key the
//     bot uses, for example 'universities').
//   - ready: a Promise. Resolve it once the game can take guesses; reject it if loading
//     failed. Until then the shell answers Discord guesses with "game is loading", and after
//     a rejection with "game failed to load".
//   - guess(text, author): try one answer and return
//       { game, status, gained, message, found, total }
//     status is 'correct', 'already' or 'wrong'. gained is the score for this guess (0
//     unless status is 'correct'). game must equal key: the bot scores the guess under
//     result["game"], so any other value credits the points to the wrong game. message is a
//     short description of the outcome, which the bot writes to its log. found and total are
//     the current progress. Return the object
//     synchronously. If the value is not an object, or its status is none of the three, the
//     shell sends the bot { error: 'game returned an invalid result' } instead and logs the
//     value with console.error.
//   - setActive(active): the shell calls it with true when this game is on screen and false
//     when another one is, and again after the game's frame loads. Any clock should run
//     only while active, and the answer input can take focus when it becomes true.
//   - setDiscordStatus(text, kind): the Discord connection state to show; kind is '', 'on'
//     or 'off'. The shell calls it when the game is shown, when its frame loads and whenever
//     the bridge connection state changes, so expect repeated calls with the same text.
(() => {
  'use strict';

  const RECONNECT_MS = 2000;
  // Close code the bridge uses when a newer tab takes over the connection.
  const TAKEN_OVER = 4000;
  const DEFAULT_PORT = '8765';

  /**
   * Normalize a guess or alias for comparison. Must match textnorm.norm in Python;
   * games/shared/norm_cases.json holds the cases both sides are checked against.
   */
  function norm(text) {
    return String(text)
      .replace(/台/g, '臺')
      .replace(/恒/g, '恆')
      .normalize('NFKD')
      .replace(/\p{Mn}/gu, '')
      .toLowerCase()
      .replace(/\s+/g, '');
  }

  /**
   * Connect to the Discord bridge at ws://<page host>:<?ws= or 8765>.
   *
   * getGame() names the game shown now; it is sent in every hello.
   * onGuess(text, author) returns the result fields for one guess.
   * onStatus(text, kind) receives the connection state; kind is '', 'on' or 'off'.
   * Call hello() after switching games so the bot learns the new game key.
   */
  function connectBridge({ getGame, onGuess, onStatus }) {
    const port = new URLSearchParams(location.search).get('ws') || DEFAULT_PORT;
    const url = `ws://${location.hostname || '127.0.0.1'}:${port}`;
    let socket = null;
    let takenOver = false;

    function status(text, kind) {
      try {
        onStatus(text, kind);
      } catch (err) {
        console.error('[bridge] status handler failed', err);
      }
    }

    function hello() {
      if (socket && socket.readyState === WebSocket.OPEN) {
        socket.send(JSON.stringify({ type: 'hello', game: getGame() }));
      }
    }

    function answer(ws, msg) {
      let res;
      try {
        res = onGuess(msg.text, msg.author || 'Discord');
      } catch (err) {
        console.error('[bridge] guess failed', err);
        res = { error: String(err) };
      }
      ws.send(JSON.stringify({ ...res, type: 'result', id: msg.id }));
    }

    function connect() {
      const ws = new WebSocket(url);
      socket = ws;
      status('連線中', '');
      ws.addEventListener('open', () => {
        status('已連線', 'on');
        hello();
      });
      ws.addEventListener('message', (event) => {
        let msg;
        try {
          msg = JSON.parse(event.data);
        } catch (err) {
          console.error('[bridge] bad message', event.data, err);
          return;
        }
        if (msg && msg.type === 'guess') answer(ws, msg);
      });
      ws.addEventListener('close', (event) => {
        if (socket === ws) socket = null;
        if (event.code === TAKEN_OVER) {
          // Reconnecting now would take the connection back from the newer tab.
          takenOver = true;
          status('其他分頁接手中，切回這頁會接回來', 'off');
          return;
        }
        status('未連線，重試中', 'off');
        setTimeout(connect, RECONNECT_MS);
      });
    }

    document.addEventListener('visibilitychange', () => {
      if (takenOver && document.visibilityState === 'visible') {
        takenOver = false;
        connect();
      }
    });

    connect();
    return { hello };
  }

  window.GameKit = { norm, connectBridge };
})();
