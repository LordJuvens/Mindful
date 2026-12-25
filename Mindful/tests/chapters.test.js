/* The chapters in the growth panel, with the real functions out of index.html and made-up
   data. No browser. Run: node tests/chapters.test.js */
const assert = require('assert'), fs = require('fs'), path = require('path'), vm = require('vm');
const source = fs.readFileSync(path.join(__dirname, '../frontend/index.html'), 'utf8').replace(/\r\n/g, '\n');
const take = (name) => source.match(new RegExp(`^  function ${name}\\(\\w+\\) \\{[\\s\\S]*?^  }$`, 'm'))[0];
const page = {};                // nothing of a browser in here, so any use of it fails
vm.createContext(page);
vm.runInContext(take('escapeHtml') + take('chapterHtml'), page);
const show = (p) => page.chapterHtml(p);

const labels = ['Apprentice', 'Adept', 'Artisan', 'Elder', 'Sage', 'Ancient'];
const make = (reached, more = {}) => ({
  available: true, started: true, chapter_label: reached ? labels[reached - 1] : null, meaningful_days: 12,
  track: labels.map((label, i) => ({ id: label, label, reached: i < reached })),
  next: reached === 6 ? null : { id: 'x', label: labels[reached], age_days: { have: 30, need: 90 }, meaningful_days: { have: 12, need: 30 },
    kinds: { have: 1, need: 2 }, talked: true, possible: true },
  milestones: [{ id: 'chronicle_v1', label: 'Chronicle', about: 'a diary', chapter_label: 'Apprentice', earned: reached > 0, possible: true },
    { id: 'mentor_v1', label: 'Mentor', about: 'a talk', chapter_label: 'Sage', earned: false, possible: false }],
  ...more,
});

assert.strictEqual(show(undefined), '', 'an older server');
assert.ok(show({ available: false }).includes('left as they are'));
assert.ok(show(make(0, { started: false })).includes('adolescent'));

const first = show(make(1));
assert.ok(first.includes('Apprentice') && first.includes('Next: <b>Adept</b>') && first.includes('12 / 30') && first.includes('width:40%'));
assert.strictEqual((first.match(/class="reached"/g) || []).length, 1);
assert.ok(first.includes('1 of 6 chapters reached') && first.includes('give no permissions') && first.includes('can&#039;t be earned yet'));
assert.ok(!first.includes('can&#039;t count yet') && !first.includes('real conversation'));

const none = make(0);
none.next.talked = false;
assert.ok(show(none).includes('No chapter yet') && show(none).includes('real conversation'));
const stuck = make(3);
stuck.next.possible = false;
assert.ok(show(stuck).includes('can&#039;t count yet'));
const all = show(make(6));
assert.ok(all.includes('Every chapter is reached') && !all.includes('Next:'));

const bad = '<img src=x onerror="x">';
const hostile = make(1, { chapter_label: bad });
hostile.next.label = bad; hostile.track[0].label = bad; hostile.milestones[0].label = bad; hostile.milestones[0].about = bad;
assert.ok(!show(hostile).includes('<img'));

// Only for looking at, and only fetched with the rest of the panel.
for (const html of [first, all]) assert.ok(!/<button|<a |onclick|<input/.test(html));
assert.ok(!/fetch|setInterval|setTimeout|document|window/.test(take('chapterHtml')));
assert.strictEqual((source.match(/fetch\('\/api\/growth'/g) || []).length, 1);
assert.ok(source.includes("case 'CHAPTER':"));

// The two things the owner decides in the same panel.
vm.runInContext(take('styleHtml') + take('reviewHtml'), page);
const style = page.styleHtml({ subjects: [{ id: 'tone', value: 'plain', values: ['warm', 'plain'] }] });
assert.strictEqual((style.match(/aria-pressed="true"/g) || []).length, 1);
assert.ok(style.includes('data-subject="tone" data-value="plain"'));
assert.ok(!page.styleHtml({ subjects: [{ id: bad, value: bad, values: [bad] }] }).includes('<img'));
assert.strictEqual(page.reviewHtml(null), '', 'no change, so no button');
const review = page.reviewHtml({ revision: 3, fields: ['voice', bad] });
assert.ok(review.includes('data-keep="yes"') && review.includes('data-keep="no"') && !review.includes('<img'));
assert.strictEqual((source.match(/fetch\('\/api\/style'/g) || []).length, 1);

// The pretend nest, projects and what it changed about itself.
vm.runInContext(take('nestHtml') + take('projectHtml') + take('autonomyHtml'), page);
const tile = (id, label, pin) => ({ id, label, x: 4, y: 5, pin });
const nest = { revision: 0, kept: false, plan: { place: 0, pinned: ['books'], places: [0, 1], house: { x: 4, y: 3 }, tiles: [tile('books', 'Books', true), tile('stars', 'Stars', false)] } };
const drawn = page.nestHtml(nest);
assert.ok(drawn.includes('Its suggestion') && drawn.includes('pretend folders') && drawn.includes('Books stays in column 5, row 6'));
assert.ok(drawn.includes('aria-pressed="true" data-pin="books"') && drawn.includes('aria-pressed="false" data-pin="stars"'));
assert.ok(!drawn.includes('data-nest="keep" disabled'));
assert.ok(page.nestHtml({ ...nest, kept: true }).includes('data-nest="keep" disabled'), 'the same plan again is no decision');
assert.ok(!page.nestHtml({ ...nest, plan: { ...nest.plan, tiles: [tile(bad, bad, true)] } }).includes('<img'));

const steps = [{ text: 'Sort', state: 'done' }, { text: bad, state: 'open' }];
const project = (waits_for, more) => page.projectHtml({ id: 3, revision: 1, title: bad, steps, waits_for, went: null, helped: null, ...more });
for (const state of ['steps', 'tomorrow', '', 'reviewed']) {
  const html = project(state, state === 'reviewed' ? { went: bad, helped: bad } : {});
  assert.ok(!html.includes('<img'), 'the words of the owner are shown as text');
  assert.strictEqual(html.includes('data-back'), state === '', `looking back while it waits for "${state}"`);
  assert.strictEqual(html.includes('data-step='), state !== 'reviewed');
  assert.ok(html.includes('data-remove'));
}
assert.ok(project('steps').includes('data-step="0" data-state="open"'), 'clicking what is done opens it again');

assert.ok(page.autonomyHtml(null).includes('Nothing yet') && page.autonomyHtml({ available: true, tuning_log: [], proposals: [] }).includes('Nothing yet'));
const changed = page.autonomyHtml({ available: true, tuning_log: [{ param: bad, before: 1, after: 2, rationale: bad }], proposals: [{ title: bad, filename: bad }] });
assert.ok(changed.includes('1.0') && changed.includes('Proposals for you') && !changed.includes('<img') && !/<button|<a /.test(changed));
assert.ok(!/fetch|setTimeout|document|window/.test(take('nestHtml') + take('projectHtml') + take('autonomyHtml')));

// What the owner is told before erasing for good.
const body = fs.readFileSync(path.join(__dirname, '../frontend/sprites/body.js'), 'utf8').replace(/\r\n/g, '\n');
vm.runInContext(body.match(/^  function eraseNote\(d\) \{[\s\S]*?^  }$/m)[0], page);
const nothing = page.eraseNote({ description: [], diary: 0, projects: 0, proposals: 0 });
assert.ok(nothing.includes('so that stays') && nothing.includes('Backups are not changed') && !nothing.includes('these words'));
const much = page.eraseNote({ description: ['identity', 'goals'], diary: 1, projects: 1, proposals: 2 });
assert.ok(much.includes('first words: identity, goals.') && much.includes('1 in its own diary goes too'));
assert.ok(much.includes('1 of your projects has these words') && much.includes('2 of its proposals have these words'));
const unknown = page.eraseNote({ description: null, diary: null, projects: null, proposals: null });
assert.strictEqual((unknown.match(/can't be told/g) || []).length, 4);
assert.ok(body.includes('note.textContent = eraseNote(shown)') && body.includes('description: shown.description'));
assert.strictEqual((source.match(/setInterval\(/g) || []).length, 4, 'a new timer in index.html');
console.log('Chapters, style and review: states, escaping and no extra polling passed.');
