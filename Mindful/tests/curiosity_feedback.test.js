/* The two buttons under a curiosity question, with the real functions out of index.html and
   a made-up page. No browser and no server. Run: node tests/curiosity_feedback.test.js */
const assert = require('assert'), fs = require('fs'), path = require('path'), vm = require('vm');
const source = fs.readFileSync(path.join(__dirname, '../frontend/index.html'), 'utf8').replace(/\r\n/g, '\n');
const take = (name) => source.match(new RegExp(`^  (?:async )?function ${name}\\([^)]*\\) \\{[\\s\\S]*?^  }$`, 'm'))[0];
const OURS = ['questionIsFresh', 'closeQuestion', 'dropQuestion', 'dropOldQuestions', 'dropPendingRatings', 'ratingRow', 'addToMessage', 'addQuestionFeedback', 'sendRating'];
// How rows are added and trimmed: tests/renderer_retention.test.js.
const ROWS = ['cutText', 'chatText', 'staysInView', 'trimConversation', 'followsLatest', 'changeConversation', 'addRow'];
const limits = source.match(/^  const CHAT_MAX_ROWS = [\s\S]*?^  let latestTop = [^\n]*$/m)[0];
const kept = source.match(/^  const MAX_OPEN_QUESTIONS = [^\n]*\n  const openQuestions = \[\];$/m)[0];
const HANDLE = 'aB3_-'.repeat(6) + 'xy';
const [A, B, C, D] = ['A', 'B', 'C', 'D'].map((c) => c.repeat(32));
const HALF_HOUR = 30 * 60 * 1000, TOO_LATE = "This question can't be rated any more.";

class Element {
  constructor(tag) { Object.assign(this, { tag, children: [], attributes: {}, listeners: {}, textContent: '', innerHTML: '', parent: null }); }
  get isConnected() { return this === page.document.body || !!this.parent && this.parent.isConnected; }
  appendChild(child) { child.parent = this; this.children.push(child); return child; }
  remove() {
    if (this.all().includes(page.document.activeElement)) page.document.activeElement = page.document.body;
    this.parent.children = this.parent.children.filter((c) => c !== this); this.parent = null;
  }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(name, listener) { (this.listeners[name] = this.listeners[name] || []).push(listener); }
  focus(options) { focused.push(options); page.document.activeElement = this; }
  click() { if (!this.disabled) (this.listeners.click || []).forEach((l) => l({})); }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
}

let page, posts, answer, focused, inFront, wall, ticks;
function open() {
  posts = []; focused = []; inFront = true; wall = 1e12; ticks = 5000;
  answer = async () => ({ ok: true, status: 200 });
  const conversation = new Element('div'), body = new Element('body');
  body.appendChild(conversation);
  page = {
    document: { body, activeElement: body, hasFocus: () => inFront, createElement: (tag) => new Element(tag), getElementById: () => conversation },
    showSpeechBubble() {}, fetch: (...args) => { posts.push(args); return answer(); },
    chatPanelOpen: true, Date: { now: () => wall }, performance: { now: () => ticks },
  };
  page.conversation = conversation;
  vm.createContext(page);
  vm.runInContext([limits, kept, ...['escapeHtml', 'scrollToBottom', ...ROWS, 'addCompanionMessage', ...OURS, 'handleCompanionEvent'].map(take)].join('\n'), page);
}
const say = (event) => { page.handleCompanionEvent(event); return page.conversation.children.at(-1); };
const ask = (feedback) => say({ type: 'MUSE', content: 'Well?', feedback });
const buttons = (message) => message.all().filter((e) => e.tag === 'button');
const note = (message) => message.all().find((e) => e.attributes.role === 'status');
const settle = () => new Promise((done) => setImmediate(done));
const known = () => vm.runInContext('openQuestions', page);
const sent = () => posts.map((p) => JSON.parse(p[1].body).handle);
const later = (ms) => { wall += ms; ticks += ms; };
/** The question is still there, without buttons, and old ones that someone kept do nothing. */
function closed(message, old) {
  const before = posts.length;
  old.forEach((b) => { b.disabled = false; b.click(); });
  assert.strictEqual(posts.length, before);
  assert.strictEqual(buttons(message).length, 0);
  assert.strictEqual(note(message).textContent, TOO_LATE);
  assert.ok(message.isConnected && message.innerHTML.includes('Well?'));
}

(async () => {
  // Only under a question that has a right handle.
  open();
  for (const event of [{ type: 'MUSE' }, { type: 'OBSERVE', feedback: HANDLE }, { type: 'TIRED', feedback: HANDLE }, { type: 'MUSE', feedback: '' },
    { type: 'MUSE', feedback: 7 }, { type: 'MUSE', feedback: [HANDLE] }, { type: 'MUSE', feedback: HANDLE + 'A' }, { type: 'MUSE', feedback: '<img src=x onerror=x>' }]) {
    assert.strictEqual(buttons(say({ content: 'Hm.', ...event })).length, 0, JSON.stringify(event));
  }
  assert.strictEqual(known().length, 0);

  // The words are text, the handle is nowhere on the page, and nothing is sent by itself.
  const message = say({ type: 'MUSE', content: '<img src=x>', feedback: HANDLE });
  await settle();
  assert.ok(!message.innerHTML.includes('<img') && message.innerHTML.includes('&lt;img'));
  assert.deepStrictEqual(buttons(message).map((b) => [b.type, b.textContent]), [['button', 'Worth asking'], ['button', 'Not useful']]);
  assert.ok(message.all().some((e) => e.attributes.role === 'group' && e.attributes['aria-label']));
  for (const e of message.all()) {
    assert.ok(!JSON.stringify({ ...e, parent: null, children: [], listeners: {} }).includes(HANDLE));
  }
  assert.strictEqual(posts.length, 0);

  // One click, one request, also when both are clicked twice before the answer.
  const [yes, no] = buttons(message);
  yes.focus();
  yes.click(); yes.click(); no.click();
  [yes, no].forEach((b) => { assert.strictEqual(b.disabled, true); b.disabled = false; b.click(); });
  await settle();
  assert.strictEqual(posts.length, 1);
  assert.strictEqual(posts[0][0], '/api/curiosity/feedback');
  assert.strictEqual(posts[0][1].method, 'POST');
  assert.deepStrictEqual(JSON.parse(posts[0][1].body), { handle: HANDLE, choice: 'positive' });
  assert.strictEqual(buttons(message).length, 0);
  assert.ok(note(message).textContent.includes('noted'));
  assert.strictEqual(page.document.activeElement, note(message), 'the focus is not lost with the button');
  assert.strictEqual(focused.at(-1).preventScroll, true);

  // What else can come of it. Never a second try.
  for (const [result, words] of [[async () => ({ ok: false, status: 409 }), "can't be rated"], [async () => ({ ok: false, status: 503 }), 'could not be saved'],
    [async () => { throw new Error('offline'); }, 'could not be saved']]) {
    open();
    answer = result;
    const other = ask(HANDLE), typing = page.document.body.appendChild(new Element('textarea'));
    buttons(other)[1].click();
    typing.focus();
    await settle();
    assert.strictEqual(JSON.parse(posts[0][1].body).choice, 'negative');
    assert.ok(note(other).textContent.includes(words));
    assert.strictEqual(buttons(other).length, 0);
    assert.strictEqual(page.document.activeElement, typing, 'the owner goes on typing');
    assert.strictEqual(posts.length, 1);
  }

  // Three questions: the first makes room, the newest can be rated.
  open();
  const first = ask(A), old = buttons(first);
  const second = ask(B), third = ask(C);
  closed(first, old);
  assert.deepStrictEqual(Array.from(known(), (q) => q.handle), [B, C]);
  assert.deepStrictEqual([second, third].map((m) => buttons(m).length), [2, 2]);
  assert.strictEqual(focused.length, 0);
  buttons(third)[0].click();
  await settle();
  assert.deepStrictEqual(sent(), [C]);
  assert.ok(note(third).textContent.includes('noted'));
  buttons(second)[0].click();
  assert.deepStrictEqual(sent(), [C, B]);

  // A used one counts for the two, and makes room before one that still works.
  open();
  const waiting = ask(A);
  buttons(ask(B))[0].click();
  await settle();
  assert.strictEqual(known().length, 2);
  ask(C);
  assert.deepStrictEqual(Array.from(known(), (q) => q.handle), [A, C]);
  assert.strictEqual(buttons(waiting).length, 2);

  // One that makes room while its answer is on the way is let go: that answer changes nothing.
  open();
  let arrive;
  answer = () => new Promise((done) => { arrive = done; });
  const onTheWay = ask(A);
  buttons(onTheWay)[0].click();
  ask(B); ask(C);
  assert.strictEqual(known().length, 2);
  arrive({ ok: true, status: 200 });
  await settle();
  assert.strictEqual(note(onTheWay).textContent, 'Rating no longer tracked here.');
  assert.deepStrictEqual([buttons(onTheWay).length, focused.length], [0, 0]);
  assert.deepStrictEqual(sent(), [A]);

  // The same handle again: the words are shown, but there is one pair of buttons, also after it was used or is too old.
  open();
  const once = ask(A);
  assert.strictEqual(buttons(ask(A)).length, 0);
  assert.deepStrictEqual([buttons(once).length, known().length], [2, 1]);
  buttons(once)[0].click();
  await settle();
  assert.strictEqual(buttons(ask(A)).length, 0);
  later(HALF_HOUR);
  assert.strictEqual(buttons(ask(A)).length, 0);
  assert.deepStrictEqual([sent().length, known().length], [1, 0]);

  // Half an hour on either clock, or a clock that was set back.
  for (const [change, works] of [[() => later(HALF_HOUR - 1), true], [() => later(HALF_HOUR), false], [() => { wall += HALF_HOUR; }, false],
    [() => { ticks += HALF_HOUR; }, false], [() => { wall -= 1; }, false], [() => { ticks -= 1; }, false], [() => { wall = NaN; }, false]]) {
    open();
    const clicked = ask(A), pair = buttons(clicked);
    change();
    pair[0].focus();
    pair[0].click(); pair[0].click();
    await settle();
    assert.strictEqual(posts.length, works ? 1 : 0, String(change));
    assert.strictEqual(page.document.activeElement, note(clicked));
    if (!works) { closed(clicked, pair); assert.strictEqual(known().length, 0); }

    open();
    const left = ask(A), leftPair = buttons(left);
    change();
    ask(D);                                 // the next question clears what is too old
    assert.strictEqual(known().length, works ? 2 : 1);
    if (works) assert.strictEqual(buttons(left).length, 2); else closed(left, leftPair);
  }

  // While the answer is on the way the owner goes elsewhere: the focus stays where it is.
  for (const [what, leave, takes] of [['nothing', () => {}, true], ['the button lost it when it was disabled', () => { page.document.activeElement = page.document.body; }, true],
    ['another program', () => { inFront = false; }, false], ['the chat was closed', () => { page.chatPanelOpen = false; }, false],
    ['the question is gone', (m) => { m.parent.children = []; m.parent = null; }, false],
    ['typing', () => page.document.body.appendChild(new Element('textarea')).focus(), false]]) {
    open();
    answer = () => new Promise((done) => { arrive = done; });
    const asked = ask(A), [button] = buttons(asked);
    button.focus();
    button.click();
    leave(asked);
    const before = focused.length;
    arrive({ ok: true, status: 200 });
    await settle();
    assert.strictEqual(focused.length - before, takes ? 1 : 0, what);
    assert.strictEqual(page.document.activeElement === note(asked), takes, what);
    assert.ok(note(asked).textContent.includes('noted'), what);
  }

  // A new question takes no focus, except to keep it near a button that goes.
  open();
  const reached = ask(A);
  buttons(reached)[1].focus();
  ask(B); ask(C);
  assert.strictEqual(page.document.activeElement, note(reached));

  for (const code of [kept, ...OURS.map(take)]) {
    assert.ok(!/innerHTML|Storage|console|setTimeout|setInterval|requestAnimationFrame|\.id\b|dataset|cookie|indexedDB/.test(code));
  }
  assert.strictEqual((source.match(/\/api\/curiosity/g) || []).length, 1);
  assert.ok(source.includes('.question-feedback button:focus-visible'));
  console.log('Curiosity feedback: only tagged questions, two at most, one request, no stolen focus, safe text and calm endings passed.');
})().catch((err) => { console.error(err); process.exitCode = 1; });
