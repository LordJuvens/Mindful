/* Offline check of the actual UI focus-state function, with a made-up bridge. */
const assert = require('assert'), fs = require('fs'), path = require('path'), vm = require('vm');
const source = fs.readFileSync(path.join(__dirname, '../frontend/index.html'), 'utf8');
const script = source.match(/^  function syncKeyboardInput\(\) \{[\s\S]*?^  }$/m)[0];
for (const match of source.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/gi)) {
  if (match[1].trim()) new vm.Script(match[1]);
}
const requested = [], feed = {active: false};
const context = {chatPanelOpen: false, nameDialogShown: false, growthPanelOpen: false, window: {pywebview: {api: {set_keyboard_input: async enabled => { requested.push(enabled); }}}},
  document: {getElementById: () => ({classList: {contains: () => feed.active}})}};
vm.createContext(context);
vm.runInContext('let keyboardSync = Promise.resolve();' + script, context);
(async () => {
  const sync = () => vm.runInContext('syncKeyboardInput()', context);
  sync(); context.chatPanelOpen = true; sync(); context.nameDialogShown = true; sync();
  context.chatPanelOpen = false; sync(); context.nameDialogShown = false; sync();
  feed.active = true; sync(); feed.active = false; sync();
  context.growthPanelOpen = true; sync(); context.growthPanelOpen = false; sync();
  await vm.runInContext('keyboardSync', context);
  assert.deepStrictEqual(requested, [false, true, true, true, false, true, false, true, false]);
  for (const name of ['toggleGrowthPanel', 'openChatPanel', 'closeChatPanel', 'openFeedOverlay', 'closeFeedOverlay']) {
    const fn = source.match(new RegExp(`^  function ${name}\\(\\) \\{[\\s\\S]*?^  }$`, 'm'));
    assert.ok(fn && fn[0].includes('syncKeyboardInput()'), `${name} must synchronize keyboard mode`);
  }
  console.log('Keyboard focus state, serialized requests, nested panels and script syntax passed.');
})().catch(err => { console.error(err); process.exitCode = 1; });