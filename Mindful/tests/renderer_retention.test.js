/* The chat view keeps a limited number of rows, and there is one event stream or one retry.
   The real functions out of index.html with a made-up page, clock, timers, EventSource and
   server. No browser and no network. Run: node tests/renderer_retention.test.js */
const assert = require('assert'), fs = require('fs'), path = require('path'), vm = require('vm');
require('v8').setFlagsFromString('--expose-gc');
const gc = vm.runInNewContext('gc');
const source = fs.readFileSync(path.join(__dirname, '../frontend/index.html'), 'utf8').replace(/\r\n/g, '\n');
const take = (name) => source.match(new RegExp(`^  (?:async )?function ${name}\\([^)]*\\) \\{[\\s\\S]*?^  }$`, 'm'))[0];
const between = (from, to) => source.slice(source.indexOf(`// ── ${from} ─`), source.indexOf(`// ── ${to} ─`));
const SSE = between('SSE', 'Conversation'), CHAT = between('Conversation', 'Input');
const NOTICE = source.match(/<div id="older-notice" role="note" hidden>([^<]*)<\/div>/)[1];
const code = [...['sseSource', 'sseRetryTimer'].map((n) => source.match(new RegExp(`^  let ${n} = null;$`, 'm'))[0]),
  source.match(/^  const SPEECH_MAX_CHARS = \d+;/m)[0], SSE, CHAT, take('sendMessage'), take('showSpeechBubble'), take('escapeHtml')].join('\n');

const unescape = (s) => s.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#039;/g, "'").replace(/&amp;/g, '&');
class Element {
  constructor(tag, id = '') {
    Object.assign(this, { tag, id, className: '', children: [], own: '', attributes: {}, listeners: {}, parent: null, hidden: false, disabled: false, value: '', style: {} });
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  get isConnected() { return this === page.document.body || !!this.parent && this.parent.isConnected; }
  get textContent() { return this.own + this.children.map((c) => c.textContent).join(''); }
  set textContent(text) { this.children = []; this.own = '' + text; }
  set innerHTML(html) {
    this.children = []; this.own = '';
    const bubble = html.match(/^<div class="bubble">([\s\S]*)<\/div>$/);
    if (!bubble) { this.own = html.replace(/<[^>]*>/g, ''); return; }
    assert.ok(!/[<>"']/.test(bubble[1]), 'text that is not escaped');
    const inner = this.appendChild(new Element('div'));
    inner.className = 'bubble'; inner.own = unescape(bubble[1]);
  }
  appendChild(child) { child.parent = this; this.children.push(child); return child; }
  remove() {
    if (!this.parent) return;
    if (this.contains(page.document.activeElement)) page.document.activeElement = page.document.body;
    this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null;
  }
  removeAttribute(name) { if (name === 'id') this.id = ''; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, listener) { (this.listeners[name] = this.listeners[name] || []).push(listener); }
  focus() { focused += 1; page.document.activeElement = this; }
  click() { if (!this.disabled) (this.listeners.click || []).forEach((l) => l({})); }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
  contains(other) { return this.all().includes(other); }
  get height() { return this.hidden ? 0 : 20 + 16 * Math.ceil(this.textContent.length / 40); }
  getBoundingClientRect() {
    if (this === conversation) return { top: 0, bottom: this.clientHeight };
    let top = -conversation.scrollTop;
    for (const row of conversation.children) { if (row === this) break; top += row.height; }
    return { top, bottom: top + this.height };
  }
}
class Conversation extends Element {
  constructor() { super('div', 'conversation'); this.clientHeight = 300; this.at = 0; }
  get scrollHeight() { return Math.max(this.clientHeight, this.children.reduce((sum, r) => sum + r.height, 0)); }
  get scrollTop() { return this.at = Math.max(0, Math.min(this.at, this.scrollHeight - this.clientHeight)); }
  set scrollTop(y) { this.at = y; this.scrollTop; }
}
class FakeSource {
  constructor(url) {
    if (FakeSource.broken) throw new Error('no stream');
    assert.strictEqual(url, '/api/events'); this.closes = 0; streams.push(this);
  }
  close() { this.closes += 1; }
}

let page, conversation, notice, posts, answer, focused, wall, timers, streams, polls, pageEvents;
function open() {
  posts = []; focused = 0; wall = 1e12; timers = []; streams = []; polls = 0; pageEvents = {}; FakeSource.broken = false;
  answer = async () => ({ ok: true, status: 200 });
  const others = {};
  page = {
    document: { activeElement: null, hasFocus: () => true, createElement: (tag) => new Element(tag),
      getElementById: (id) => conversation.all().find((e) => e.id === id) || (id.endsWith('-wrap') ? null : others[id] = others[id] || page.document.body.appendChild(new Element('div', id))) },
    window: { MINDFUL_SPRITE_STATES: {}, addEventListener: (name, f) => { (pageEvents[name] = pageEvents[name] || []).push(f); } },
    fetch: (...args) => { posts.push(args); return answer(...args); }, AbortController, TextDecoder, EventSource: FakeSource,
    setTimeout: (run, ms) => { timers.push({ run, ms, on: true }); return timers.length; },
    clearTimeout: (id) => { if (id) timers[id - 1].on = false; },
    pollState: () => { polls += 1; }, pollXp() {}, positionBubbleAboveSprite() {},
    spriteEngine: null, speechBubbleTimer: null, isWaitingForResponse: false, isSleeping: false, chatPanelOpen: true,
    Date: { now: () => wall }, performance: { now: () => wall },
  };
  page.document.body = page.document.activeElement = new Element('body');
  conversation = page.document.body.appendChild(new Conversation());
  notice = conversation.appendChild(new Element('div', 'older-notice'));
  notice.own = NOTICE; notice.hidden = true;
  vm.createContext(page);
  vm.runInContext(code, page);
}
const run = (js) => vm.runInContext(js, page);
const settle = () => new Promise((done) => setImmediate(done));
const last = () => conversation.children.at(-1);
const say = (content, type = 'OBSERVE') => { page.handleCompanionEvent({ type, content }); return last(); };
const handleOf = (n) => String(n).padStart(32, 'h');
const ask = (n) => { page.handleCompanionEvent({ type: 'MUSE', content: 'Well?', feedback: handleOf(n) }); return last(); };
const buttons = (row) => row.all().filter((e) => e.tag === 'button');
const status = (row) => row.all().find((e) => e.attributes.role === 'status');
const fill = (n, text = 'x') => { for (let i = 0; i < n; i++) say(text); };
const texts = () => conversation.children.slice(1).map((r) => r.textContent);
const halfPair = (s) => /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/.test(s);
const limits = () => ({ MAX_ROWS: run('CHAT_MAX_ROWS'), MAX_TEXT: run('CHAT_MAX_TEXT'), ROW: run('CHAT_ROW_TEXT'), STREAM: run('CHAT_STREAM_TEXT'), CUT: run('CHAT_CUT') });
/** A server that answers a rating only when the test says so. honest: the request heeds its signal. */
function hold(honest = false) {
  const held = [];
  answer = (url, { signal }) => new Promise((done, fail) => {
    held.push({ done, fail });
    if (honest) signal.addEventListener('abort', () => fail(new Error('aborted')));
  });
  return held;
}
const UNTRACKED = 'Rating no longer tracked here.', TOO_LATE = "This question can't be rated any more.";
const aborted = () => posts.map((p) => p[1].signal.aborted);
/** Everything that a late answer could change. */
const seen = () => [texts(), conversation.all().length, focused, posts.length, page.document.activeElement];
const top = { rows: 0, text: 0 };
function withinLimits() {
  const rows = conversation.children.length, text = conversation.textContent.length;
  top.rows = Math.max(top.rows, rows); top.text = Math.max(top.text, text);
  assert.ok(rows <= 120 && text <= 100000, `${rows} rows, ${text} units`);
  assert.strictEqual(conversation.children[0], notice);
  assert.ok(run('openQuestions').length <= 2);
}

/** A streamed answer that the test sends piece by piece. */
function chat(text, response = {}) {
  const waiting = [], ready = [];
  const deliver = (item) => (waiting.length ? waiting.shift()(item) : ready.push(item));
  const read = () => new Promise((done) => (ready.length ? done(ready.shift()) : waiting.push(done))).then((item) => { if (item instanceof Error) throw item; return item; });
  answer = async (url) => (url === '/api/chat/stream' ? { ok: true, body: { getReader: () => ({ read }) }, ...response } : { ok: true, status: 200 });
  page.document.getElementById('message-input').value = text;
  const finished = page.sendMessage();
  return {
    finished, user: conversation.children.at(-2), stream: last(),
    raw: async (s) => { deliver({ done: false, value: new TextEncoder().encode(s) }); await settle(); },
    async send(event) { await this.raw(`data: ${JSON.stringify(event)}\n\n`); },
    async end() { deliver({ done: true }); await finished; },
    async fail() { deliver(new Error('cut off')); await finished; },
  };
}
function released() {
  assert.strictEqual(run('activeChat'), null);
  assert.strictEqual(page.isWaitingForResponse, false);
  assert.strictEqual(page.document.getElementById('send-btn').disabled, false);
  withinLimits();
}

const tests = {
  'the limits fit together'() {
    open();
    const { MAX_ROWS, MAX_TEXT, ROW, STREAM } = limits();
    // the answer, the owner's message, two questions, a focused one, the newest message, the notice and dots
    assert.ok(STREAM + 5 * ROW + 3 * run('CHAT_RATING_TEXT') + NOTICE.length + 500 <= MAX_TEXT);
    assert.ok(MAX_ROWS > 8);
    assert.strictEqual(NOTICE, 'Older messages are not shown in this view.');
    assert.strictEqual((source.match(/getElementById\('conversation'\)\.appendChild/g) || []).length, 0);
    assert.ok(!/setInterval|localStorage|sessionStorage|indexedDB|console/.test(SSE + CHAT + take('sendMessage')));
  },

  async 'ten thousand rows of every kind'() {
    open();
    fill(119);
    assert.ok(notice.hidden && conversation.children.length === 120);
    const typing = page.document.body.appendChild(new Element('textarea')); typing.focus(); focused = 0;
    const odd = ['', '😀'.repeat(30), '\uD800 half', '<img src=x onerror=x>', 'é\u0000\u202E"&\'', null, undefined, 7, {}, 'long '.repeat(5000), 'plain'];
    const gone = [];
    for (let i = 0; i < 10000; i++) {
      const text = odd[i % odd.length];
      [() => say(text, 'OBSERVE'), () => page.addSystemMessage(text), () => page.addUserMessage(text), () => page.addCompanionMessage(text), () => ask(i)][i % 5]();
      if (i % 1000 === 0) gone.push(new WeakRef(last()));
      withinLimits();
      page.addSystemMessage('#' + i);
      withinLimits();
    }
    assert.strictEqual(last().textContent, '#9999');
    assert.ok(!notice.hidden);
    const numbers = texts().filter((t) => /^#\d+$/.test(t)).map((t) => +t.slice(1));
    assert.ok(numbers.length > 5 && numbers.every((n, i) => !i || n === numbers[i - 1] + 1), 'the order');
    assert.strictEqual(conversation.all().filter((e) => e.id === 'older-notice').length, 1);
    assert.deepStrictEqual([posts.length, focused, page.document.activeElement === typing], [0, 0, true]);
    await settle(); gc(); await settle(); gc();
    assert.strictEqual(gone.filter((ref) => ref.deref()).length, 0, 'something holds on to rows that are gone');
  },

  async 'a long message is marked, never cut through a character, and sent whole'() {
    open();
    const { ROW, CUT } = limits();
    for (const long of ['😀'.repeat(ROW), 'a' + '😀'.repeat(ROW), 'b'.repeat(ROW + 1)]) {
      const shown = say(long).textContent;
      assert.ok(shown.endsWith(CUT) && shown.length <= ROW && shown.length > ROW - 3 && !halfPair(shown));
      assert.ok(long.startsWith(shown.slice(0, -CUT.length)));
    }
    assert.strictEqual(say('c'.repeat(ROW)).textContent, 'c'.repeat(ROW), 'what fits is whole');
    for (const start of ['', 'a']) {
      say(start + '😀'.repeat(200));
      assert.ok(!halfPair(page.document.getElementById('speech-bubble').textContent));
    }
    const long = 'a' + '😀'.repeat(30000), c = chat(long);
    assert.ok(c.user.textContent.endsWith(CUT));
    assert.deepStrictEqual(posts.map(([url, o]) => [url, o.method, o.body]), [['/api/chat/stream', 'POST', JSON.stringify({ message: long })]]);
    await c.end();
    released();
  },

  async 'the message being answered stays, whatever else comes'() {
    open();
    fill(300);
    const c = chat('hello');
    assert.strictEqual(c.stream.id, 'streaming-bubble-wrap');
    let whole = '';
    for (let i = 0; i < 460; i++) {
      const t = ` tok${i}😀`; whole += t;
      await c.send({ t });
      say(i % 7 ? 'meanwhile' : 'y'.repeat(20000)); if (i % 50 === 0) ask(i);
      assert.ok(c.user.isConnected && c.stream.isConnected);
      assert.strictEqual(c.stream.textContent, whole);
      withinLimits();
    }
    await c.send({ retry: true });
    assert.strictEqual(c.stream.textContent, '▍');
    fill(200);
    await c.send({ done: true, text: 'Better.', mood: 'calm' });
    assert.ok(c.stream.isConnected && c.stream.textContent === 'Better.');
    await c.end();
    released();
    assert.ok(c.stream.isConnected && c.stream.id === '');
    fill(200);
    assert.ok(!c.user.isConnected && !c.stream.isConnected, 'an old one goes like any other');
    withinLimits();
  },

  async 'every way in which an answer ends lets go of it'() {
    for (const [name, response, act, words] of [
      ['refused', { ok: false, status: 503 }, (c) => c.finished, 'Something went wrong. Try again.'],
      ['reader fails', {}, async (c) => { await c.send({ t: 'part' }); await c.fail(); }, "Couldn't reach Mindful."],
      ['error event', {}, async (c) => { await c.send({ error: 'No model.' }); await c.end(); }, 'No model.'],
      ['ends without done', {}, async (c) => { await c.send({ t: 'half' }); await c.end(); }, 'half'],
      ['bad lines', {}, async (c) => { await c.raw('data: {oops\n: heartbeat\ndata: {"t":"ok"}\n'); await c.end(); }, 'ok'],
      ['done without text', {}, async (c) => { await c.send({ t: 'all' }); await c.send({ done: true, text: '' }); await c.end(); }, 'all'],
    ]) {
      open(); fill(200);
      const c = chat('hello', response);
      await act(c);
      released();
      assert.strictEqual(last().textContent, words, name);
      assert.strictEqual(texts().filter((t) => t === 'hello').length, 1, name);
      assert.strictEqual(c.stream.isConnected, last() === c.stream, name);
      fill(200);
      assert.ok(!c.user.isConnected && !c.stream.isConnected, name);
    }
    open(); fill(200);
    answer = async () => { throw new Error('offline'); };
    page.document.getElementById('message-input').value = 'hello';
    await page.sendMessage();
    released();
    assert.strictEqual(last().textContent, "Couldn't reach Mindful.");
  },

  async 'an answer far over the limit is marked and stays within the budget'() {
    open(); fill(50, 'z'.repeat(5000));
    const { STREAM, CUT } = limits(), c = chat('go on');
    for (let i = 0; i < 60; i++) { await c.send({ t: 'a' + '😀'.repeat(500) }); withinLimits(); }
    assert.ok(c.stream.textContent.endsWith(CUT) && c.stream.textContent.length <= STREAM && !halfPair(c.stream.textContent));
    await c.send({ retry: true }); await c.send({ t: 'short' });
    assert.strictEqual(c.stream.textContent, 'short');
    await c.send({ done: true, text: 'd'.repeat(STREAM) });
    assert.strictEqual(c.stream.textContent, 'd'.repeat(STREAM), 'up to the limit it is whole');
    await c.end(); released();
  },

  async 'questions that can be rated stay, and still work'() {
    open();
    const one = ask(1), two = ask(2);
    fill(1000);
    assert.ok(one.isConnected && two.isConnected);
    buttons(two)[0].click(); await settle();
    assert.deepStrictEqual(posts.map((p) => JSON.parse(p[1].body)), [{ handle: handleOf(2), choice: 'positive' }]);
    assert.strictEqual(status(two).textContent, 'Thanks, noted.');
    assert.strictEqual(buttons(ask(2)).length, 0, 'the same question again');
    buttons(one)[1].click(); await settle();
    assert.strictEqual(posts.length, 2);
    // Too old: it goes with its row, without words, focus or a request.
    open();
    const old = ask(1), pair = buttons(old);
    wall += 30 * 60 * 1000;
    fill(200);
    assert.ok(!old.isConnected && buttons(old).length === 0 && status(old).textContent === '');
    pair[0].click(); await settle();
    assert.deepStrictEqual([run('openQuestions').length, posts.length, focused], [0, 0, 0]);
  },

  async 'a focused button keeps its row, until the focus goes elsewhere'() {
    open();
    const row = ask(1);
    buttons(row)[0].focus();
    ask(2); ask(3);                                  // now the focus is on the words that replace the buttons
    assert.strictEqual(page.document.activeElement, status(row));
    fill(500);
    assert.ok(row.isConnected && page.document.activeElement === status(row));
    page.document.activeElement = page.document.body;
    const before = focused;
    fill(1);
    assert.ok(!row.isConnected && focused === before);
  },

  async 'cancelled before its row is trimmed, while its rating is on the way'() {
    for (const honest of [true, false]) {            // a fetch that heeds the signal, and one that doesn't
      open();
      const held = hold(honest), row = ask(1);
      buttons(row)[0].click();
      ask(2);
      assert.deepStrictEqual(aborted(), [false], 'one of the two: it may finish');
      ask(3);
      assert.ok(row.isConnected);
      assert.deepStrictEqual([aborted(), status(row).textContent, buttons(row).length], [[true], UNTRACKED, 0]);
      page.chatPanelOpen = false;
      fill(200);
      assert.ok(!row.isConnected);
      const before = seen();
      held[0].done({ ok: true, status: 200 }); await settle();
      assert.deepStrictEqual(seen(), before);
      assert.deepStrictEqual([status(row).textContent, focused, posts.length], [UNTRACKED, 0, 1]);

      // Too old, and trimmed before anything else noticed: no words at all.
      open();
      const late = hold(honest), old = ask(1);
      buttons(old)[0].click();
      wall += 30 * 60 * 1000;
      fill(200);
      assert.deepStrictEqual([old.isConnected, aborted(), run('openQuestions').length], [false, [true], 0]);
      late[0].done({ ok: true, status: 200 }); await settle();
      assert.deepStrictEqual([status(old).textContent, buttons(old).length, focused, posts.length], ['', 0, 0, 1]);
    }
  },

  async 'three ratings on the way: the first is let go, the other two still count'() {
    const endings = { saved: (h) => h.done({ ok: true, status: 200 }), refused: (h) => h.done({ ok: false, status: 409 }), failed: (h) => h.fail(new Error('offline')) };
    const holdsNothing = (q) => !Object.values(q).some((v) => (v && typeof v === 'object') || typeof v === 'function');
    for (const [name, end] of Object.entries(endings)) for (const kind of ['honest', 'deaf', 'no AbortController']) {
      const what = `${name}, ${kind}`;
      open();
      if (kind === 'no AbortController') page.AbortController = undefined;
      const held = hold(kind === 'honest'), rows = [], pairs = [];
      let record;
      for (let n = 1; n <= 3; n++) {
        rows.push(ask(n)); pairs.push(buttons(rows.at(-1)));
        if (n === 1) { record = run('openQuestions')[0]; pairs[0][0].focus(); focused = 0; }
        pairs.at(-1)[0].click();
        if (kind === 'no AbortController') assert.ok(posts.every((p) => p[1].signal === undefined));
        else assert.deepStrictEqual(aborted(), posts.map((_, i) => i < posts.length - 2), what);
      }
      const [first, second, third] = rows;
      assert.ok(rows.every((r) => r.isConnected));
      assert.deepStrictEqual([status(first).textContent, buttons(first).length, focused], [UNTRACKED, 0, 0], what);
      assert.strictEqual(page.document.activeElement, page.document.body, 'the button that goes gives its focus to nothing');
      assert.ok(holdsNothing(record) && record.handle === null && !run('questionRows').has(first));
      pairs[0].forEach((b) => { b.disabled = false; b.click(); });
      const before = seen();
      end(held[0]); await settle();
      assert.deepStrictEqual(seen(), before, what);
      assert.strictEqual(posts.length, 3);

      held[1].done({ ok: true, status: 200 }); held[2].done({ ok: true, status: 200 }); await settle();
      assert.deepStrictEqual([first, second, third].map((r) => status(r).textContent), [UNTRACKED, 'Thanks, noted.', 'Thanks, noted.']);
      assert.strictEqual(page.document.activeElement, status(second), 'the first answer that still counts');
      assert.deepStrictEqual(posts.map((p) => JSON.parse(p[1].body)), [1, 2, 3].map((n) => ({ handle: handleOf(n), choice: 'positive' })));
      // Of a used one only the handle and the age stay.
      assert.deepStrictEqual(Array.from(run('openQuestions'), (q) => [q.handle, holdsNothing(q)]), [[handleOf(2), true], [handleOf(3), true]]);
      assert.ok(rows.every((r) => !run('questionRows').has(r)));
    }
  },

  async 'a hundred and ten ratings that never end, all in view'() {
    open();
    const held = hold(), parts = [], rows = [];
    // In a function of its own, so that this one doesn't hold the last buttons while it waits.
    const rate = (i) => {
      const row = ask(i);
      rows.push(new WeakRef(row)); parts.push(...buttons(row).map((b) => new WeakRef(b)));
      buttons(row)[0].click();
      assert.deepStrictEqual(aborted(), posts.map((_, n) => n < posts.length - 2));
      withinLimits();
    };
    for (let i = 0; i < 110; i++) rate(i);
    assert.deepStrictEqual([posts.length, focused, conversation.children.length], [110, 0, 111]);
    assert.strictEqual(texts().filter((t) => t === 'Well?' + UNTRACKED).length, 108);
    await settle(); gc(); await settle(); gc();
    assert.strictEqual(parts.filter((ref) => ref.deref()).length, 4, 'only the buttons of the last two are left');
    const before = seen();
    held.slice(0, 108).forEach((h, i) => (i % 2 ? h.fail(new Error('late')) : h.done({ ok: true, status: 200 }))); await settle();
    assert.deepStrictEqual(seen(), before);
    wall += 30 * 60 * 1000;
    fill(300);
    assert.ok(aborted().every(Boolean));
    await settle(); gc(); await settle(); gc();
    assert.strictEqual(rows.filter((ref) => ref.deref()).length, 0, 'the last two never ended, and still hold no row');
    held.slice(108).forEach((h) => h.done({ ok: true, status: 200 })); await settle();
    assert.deepStrictEqual([posts.length, focused], [110, 0]);
  },

  async 'too old while its rating is on the way'() {
    const HALF_HOUR = 30 * 60 * 1000;
    for (const [wallBy, ticksBy] of [[HALF_HOUR, HALF_HOUR], [HALF_HOUR, 0], [0, HALF_HOUR], [-1, 0], [0, -1]]) {
      const start = () => {
        open();
        let ticks = 5000;
        page.performance = { now: () => ticks };
        return () => { wall += wallBy; ticks += ticksBy; };
      };
      // A new question notices it.
      let pass = start(), held = hold(), row = ask(1);
      buttons(row)[0].click(); pass(); ask(2);
      assert.deepStrictEqual([aborted(), status(row).textContent, buttons(row).length, focused], [[true], UNTRACKED, 0, 0]);
      const before = seen();
      held[0].done({ ok: true, status: 200 }); await settle();
      assert.deepStrictEqual(seen(), before);
      // A click on another question does, and sends nothing.
      pass = start(); held = hold(); row = ask(1);
      const other = ask(2);
      buttons(row)[0].click(); pass(); buttons(other)[0].click();
      assert.deepStrictEqual([aborted(), status(row).textContent, status(other).textContent, focused], [[true], UNTRACKED, TOO_LATE, 0]);
      assert.strictEqual(run('openQuestions').length, 0);
      // Its own answer does, and is not shown as an outcome.
      pass = start(); held = hold(); row = ask(1);
      buttons(row)[0].click(); pass();
      held[0].done({ ok: true, status: 200 }); await settle();
      assert.deepStrictEqual([status(row).textContent, buttons(row).length, focused, posts.length, run('openQuestions').length], [UNTRACKED, 0, 0, 1, 0]);
    }
  },

  async 'the same question again, and who makes room'() {
    open();
    let held = hold();
    const row = ask(1);
    buttons(row)[0].click();
    assert.strictEqual(buttons(ask(1)).length, 0);
    assert.deepStrictEqual(aborted(), [false], 'the first one goes on');
    held[0].done({ ok: true, status: 200 }); await settle();
    assert.strictEqual(status(row).textContent, 'Thanks, noted.');
    assert.strictEqual(buttons(ask(1)).length, 0);
    const two = ask(2), three = ask(3);              // the used one makes room first
    assert.deepStrictEqual([buttons(two).length, buttons(three).length, posts.length], [2, 2, 1]);
    assert.strictEqual(status(row).textContent, 'Thanks, noted.', 'and keeps its outcome');
    // A rating on its way is not cancelled for an older question that nobody rated.
    open(); held = hold();
    const unrated = ask(1), rated = ask(2);
    buttons(rated)[0].click();
    ask(3);
    assert.deepStrictEqual([aborted(), status(unrated).textContent], [[false], TOO_LATE]);
    held[0].done({ ok: true, status: 200 }); await settle();
    assert.strictEqual(status(rated).textContent, 'Thanks, noted.');
  },

  'the focus follows only an unrated question, and only for someone who is there'() {
    for (const [leave, takes] of [[() => {}, 1], [() => { page.chatPanelOpen = false; }, 0], [() => { page.document.hasFocus = () => false; }, 0],
      [() => { page.document.activeElement = page.document.body; }, 0]]) {
      open();
      const row = ask(1);
      buttons(row)[1].focus(); focused = 0;
      leave(); ask(2); ask(3);
      assert.deepStrictEqual([focused, status(row).textContent, posts.length], [takes, TOO_LATE, 0]);
    }
  },

  async 'a question that finds no room gets no buttons'() {
    open();
    const before = ask(1);
    page.addTypingIndicator();
    page.document.getElementById('typing-indicator-wrap').own = 'q'.repeat(100000);   // more than may ever stay
    const made = [], create = page.document.createElement;
    page.document.createElement = (tag) => { const e = create(tag); made.push(e); return e; };
    ask(2); ask(3);
    const messages = made.filter((e) => e.className === 'message companion');
    assert.deepStrictEqual(messages.map((m) => [m.isConnected, run('questionRows').has(m)]), [[false, false], [false, false]]);
    assert.strictEqual(made.filter((e) => e.tag === 'button').length, 0);
    assert.deepStrictEqual(Array.from(run('openQuestions'), (q) => q.handle), [handleOf(1)], 'the older one can still be rated');
    buttons(before)[0].click(); await settle();
    assert.deepStrictEqual([posts.length, status(before).textContent], [1, 'Thanks, noted.']);
  },

  async 'leaving the page cancels a rating on its way'() {
    open();
    page.watchPageLifecycle();
    const held = hold(), row = ask(1), other = ask(2);
    buttons(row)[0].focus(); focused = 0;
    buttons(row)[0].click();
    pageEvents.pagehide[0]({}); pageEvents.pagehide[0]({});
    assert.deepStrictEqual([aborted(), status(row).textContent, buttons(row).length, buttons(other).length], [[true], UNTRACKED, 0, 2]);
    const before = seen();
    held[0].done({ ok: true, status: 200 }); await settle();
    assert.deepStrictEqual(seen(), before);
    assert.strictEqual(focused, 0);
  },

  async 'requests that never end hold no rows'() {
    open();
    const never = [], gone = [];
    answer = () => new Promise((done) => { never.push(done); });
    // In a function of its own: this one waits below, and would itself hold the last `row`.
    const rate = (i) => {
      const row = ask(i);
      gone.push(new WeakRef(row));
      buttons(row)[0].click();
      assert.ok(aborted().filter((gone) => !gone).length <= 2);
      withinLimits();
    };
    for (let i = 0; i < 300; i++) rate(i);
    fill(300);
    wall += 30 * 60 * 1000;
    fill(300);
    assert.strictEqual(never.length, 300);
    assert.ok(posts.every((p) => p[1].signal.aborted));
    assert.strictEqual(run('openQuestions').length, 0);
    await settle(); gc(); await settle(); gc();
    assert.deepStrictEqual(gone.flatMap((ref, i) => (ref.deref() ? [i] : [])), [], 'which rows are still held');
    never.forEach((done) => done({ ok: true, status: 200 })); await settle();
    assert.strictEqual(focused, 0);
  },

  async 'the newest stays in view, but not for someone who reads older ones'() {
    const bottom = () => conversation.scrollHeight - conversation.clientHeight;
    open();
    fill(400, 'line '.repeat(20));
    assert.strictEqual(conversation.scrollTop, bottom());
    conversation.scrollTop = bottom() - 30; say('new');
    assert.strictEqual(conversation.scrollTop, bottom(), 'near the end counts as the end');
    conversation.clientHeight = 200; say('new');
    assert.strictEqual(conversation.scrollTop, bottom(), 'the input field grew');

    conversation.scrollTop = 3000;
    const reading = conversation.children.find((r) => r !== notice && r.getBoundingClientRect().bottom > 0);
    const at = reading.getBoundingClientRect().top;
    for (let i = 0; i < 20; i++) say(i % 2 ? 'word '.repeat(i * 9) : 'z');
    ask(1);
    assert.ok(reading.isConnected);
    assert.strictEqual(reading.getBoundingClientRect().top, at);
    // Until even that row goes: then the oldest that is left.
    fill(118);
    assert.ok(!reading.isConnected && conversation.scrollTop < bottom() - 40);

    // The owner's own message goes to the end. While it is answered one can still read back.
    const c = chat('mine');
    assert.strictEqual(conversation.scrollTop, bottom());
    await c.send({ t: 'word '.repeat(100) });
    assert.strictEqual(conversation.scrollTop, bottom());
    conversation.scrollTop = 500;
    await c.send({ t: 'word '.repeat(100) }); await c.send({ done: true, text: 'word '.repeat(300) }); await c.end();
    assert.strictEqual(conversation.scrollTop, 500);
    conversation.scrollTop = bottom(); say('new');
    assert.strictEqual(conversation.scrollTop, bottom());
    // Nobody reads in a closed panel: it opens at the newest.
    conversation.scrollTop = 0; page.chatPanelOpen = false; say('new');
    assert.strictEqual(conversation.scrollTop, bottom());
    assert.strictEqual(focused, 0);
  },

  'one event stream, or one retry'() {
    open();
    const live = () => streams.filter((s) => !s.closes), retries = () => timers.filter((t) => t.on && t.ms === 5000);
    const fire = (t) => { t.on = false; t.run(); };
    const state = (streamsNow, retriesNow) => assert.deepStrictEqual([live().length, retries().length], [streamsNow, retriesNow]);
    const hello = { data: '{"type":"CONNECTED","content":""}' };
    page.watchPageLifecycle(); page.connectSSE();
    pageEvents.pageshow[0]({ persisted: false });
    assert.strictEqual(streams.length, 1, 'the first pageshow opens nothing');
    const first = streams[0], stale = { message: first.onmessage, error: first.onerror };
    first.onmessage(hello); first.onmessage({ data: 'nonsense' });
    assert.strictEqual(polls, 1);

    for (let i = 0; i < 150; i++) { stale.error(); state(0, 1); }
    assert.deepStrictEqual([first.closes, first.onerror, first.onmessage], [1, null, null], 'closed at once: the browser does not retry');
    stale.message(hello);
    assert.strictEqual(polls, 1);
    const retry = retries()[0];
    fire(retry); state(1, 0);
    assert.strictEqual(streams.length, 2);
    retry.run(); stale.error(); stale.message(hello); state(1, 0);
    assert.deepStrictEqual([streams.length, polls], [2, 1]);
    streams[1].onmessage(hello);
    assert.strictEqual(polls, 2);
    // The same words twice are two events.
    streams[1].onmessage({ data: '{"type":"OBSERVE","content":"Hm."}' }); streams[1].onmessage({ data: '{"type":"OBSERVE","content":"Hm."}' });
    assert.deepStrictEqual(texts(), ['Hm.', 'Hm.']);
    for (const type of ['TIRED','SLEEP','REQUEST_SLEEP']) streams[1].onmessage({data:JSON.stringify({type,content:'You need to rest.'})});
    assert.deepStrictEqual(texts(), ['Hm.', 'Hm.'], 'legacy fatigue prompts remain silent');

    // Connecting while a retry waits, also when that was already about to run.
    streams[1].onerror();
    const queued = retries()[0];
    page.connectSSE(); state(1, 0);
    queued.run(); state(1, 0);
    assert.strictEqual(streams.length, 3);
    for (let i = 0; i < 20; i++) { page.connectSSE(); state(1, 0); }
    assert.ok(streams.slice(0, -1).every((s) => s.closes === 1));

    // No stream can be made at all.
    FakeSource.broken = true;
    page.connectSSE(); state(0, 1);
    for (let i = 0; i < 20; i++) { fire(retries()[0]); state(0, 1); }
    FakeSource.broken = false;
    fire(retries()[0]); state(1, 0);

    // The page is left and shown again.
    const [hide] = pageEvents.pagehide, [show] = pageEvents.pageshow, before = streams.length;
    const left = { ...streams.at(-1) };
    hide({}); hide({}); state(0, 0);
    left.onerror(); left.onmessage(hello); state(0, 0);
    assert.strictEqual(polls, 2);
    show({ persisted: true }); show({ persisted: true }); state(1, 0);
    assert.strictEqual(streams.length, before + 1);
    streams.at(-1).onerror(); state(0, 1);
    show({ persisted: true }); state(0, 1);
    const waiting = retries()[0];
    hide({}); state(0, 0);
    waiting.run(); state(0, 0);
    show({ persisted: true }); state(1, 0);
    assert.deepStrictEqual([pageEvents.pagehide.length, pageEvents.pageshow.length], [1, 1]);
    assert.ok(/watchPageLifecycle\(\);\n    connectSSE\(\);/.test(source));
    assert.strictEqual((source.match(/watchPageLifecycle\(\);/g) || []).length, 1);
    assert.strictEqual((source.match(/new EventSource\(/g) || []).length, 1);
  },
};

(async () => {
  let failed = 0;
  for (const [name, test] of Object.entries(tests)) {
    try { await test(); console.log('  ok   ' + name); } catch (err) { failed += 1; console.error('  FAIL ' + name + '\n', err); }
  }
  console.log(`  most at any check: ${top.rows} rows, ${top.text} units of text`);
  if (failed) process.exitCode = 1; else console.log('\nAll passed.');
})();
