// Edit this file to customise the view. Start with fictional data, not your live tab.
(async () => {
  'use strict';
  const {tab, renderer, context} = window.MyPlacePreview;
  const root = document.querySelector('#plugin-root');
  // The actual renderer uses only the preview's fictional API and in-memory storage here.
  await window[renderer].mount(root, {...tab, installed: true, enabled: true}, context);
})().catch(error => {
  console.error(error);
  document.querySelector('#plugin-root').textContent = 'Could not load this source pack. Check the browser console.';
});
