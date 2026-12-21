// The text size before the first paint (TT-31): a classic script in <head>,
// so the page never flashes at the Normal size before app.js (a deferred
// module) applies the person's step. It reads this browser's last choice;
// the key and the steps are prefs.js TEXT_KEY / TEXT_STEPS
// (tests/js/prefs.test.mjs keeps the copies equal).
(function () {
  var step = null;
  try {
    step = window.localStorage.getItem('tt.text');
  } catch (err) {
    step = null;
  }
  if (step === 'large' || step === 'larger') document.documentElement.setAttribute('data-text', step);
})();
