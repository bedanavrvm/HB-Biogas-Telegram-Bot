'use strict';
const {test,expect}=require('playwright/test');
const {mountPortalShell}=require('./fixtures/portal_shell');

for(const width of [320,390,1280])test(`Order pages inherit the Portal font at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:844});
  await mountPortalShell(page,`<main id="content">
    <section id="page-credit"><h1>Credit Analysis Queue</h1><input aria-label="Reference search"></section>
    <section id="page-batches"><header class="order-queue-header"><h1>Order Details</h1></header>
      <input id="order-search" aria-label="Order search"><a class="batch-card"><strong class="fc-name">Order HB-10</strong></a></section>
    <section class="order-detail-page"><h2>Order HB-10</h2><div class="order-client-card"><div class="name">SYNTHETIC CUSTOMER</div></div></section>
  </main>`);
  for(const dark of [false,true]){
    await page.evaluate(dark=>document.documentElement.dataset.miniappColorScheme=dark?'dark':'light',dark);
    const fonts=await page.evaluate(()=>{
      const family=node=>getComputedStyle(node).fontFamily;
      return {shared:family(document.body),credit:family(document.querySelector('#page-credit')),
        orders:[...document.querySelectorAll('#page-batches,#page-batches h1,#order-search,.batch-card,.order-detail-page,.order-detail-page h2,.order-client-card .name')].map(family)};
    });
    expect(fonts.credit).toBe(fonts.shared);
    for(const family of fonts.orders)expect(family).toBe(fonts.shared);
  }
});
