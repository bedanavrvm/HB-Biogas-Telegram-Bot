'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { test, expect } = require('playwright/test');
const root = path.resolve(__dirname, '../..');
const asset = name => path.join(root, 'core/static/miniapp', name);
const { initData } = require('./fixtures/local_mcp_fixtures.js');

test('HB comments retain resolution drafts, keep cases open, and fit narrow screens', async ({ page }, testInfo) => {
  const errors = []; page.on('pageerror', error => errors.push(error.message));
  const template = fs.readFileSync(path.join(root, 'core/templates/complaint_cases/app.html'), 'utf8')
    .replace('{% include "complaint_cases/lucide_icons.html" %}', fs.readFileSync(path.join(root, 'core/templates/complaint_cases/lucide_icons.html'), 'utf8'))
    .replace(/{#[\s\S]*?#}/g, '')
    .replace("{% static 'miniapp/jawabu-logo.png' %}", `data:image/png;base64,${fs.readFileSync(asset('jawabu-logo.png')).toString('base64')}`)
    .replace(/{% load static %}/g, '').replace(/{% include [^%]+%}/g, '')
    .replace(/{% static '[^']+' %}/g, '').replace(/<script[^>]*>[\s\S]*?<\/script>/g, '').replace(/<link[^>]*>/g, '');
  await page.setViewportSize({ width: 320, height: 800 });
  await page.setContent(template);
  await page.addStyleTag({ path: asset('components.css') });
  await page.addStyleTag({ path: asset('base.css') });
  await page.addStyleTag({ path: asset('complaint_cases.css') });
  await page.addStyleTag({ path: asset('activity_changes.css') });
  await page.addScriptTag({ path: asset('activity_changes.js') });
  await page.addScriptTag({ path: asset('utils.js') });
  await page.evaluate(initData => {
    document.body.dataset.groupId = '-100-comment-fixture';
    const item = { case_id: 'synthetic-comment', id: 'synthetic-comment', reference_number: 'CMP-TEST',
      customer_name: 'Training customer', customer_phone: '0700000000', customer_id: '123456',
      description: 'Synthetic burner issue', status: 'OPEN', revision: 1, hb_comment_count: 0,
      category: 'Product issue', branch: 'Training branch', sync_status: 'not_required', source_attribution: {type:'officer', label:'Recorded by an officer'}, resolution_comments: [], updates: [{note:'Complaint recorded.', updated_by:'Training officer', created_at:'02-Oct-2026 13:30', status:'Open', actor_affiliation:'JBL'}], evidence: [] };
    window.__commentWrites = [];
    window.__complaintFixture = item;
    const webApp = { initData, BackButton: { onClick() {}, show() {}, hide() {} }, onEvent() {} };
    window.Telegram = { WebApp: webApp };
    window.__haptics=[];
    Object.assign(window.MiniAppUtils, { initTelegram: () => webApp, setCloseProtection() {}, haptic(kind) {window.__haptics.push(kind);} });
    window.ComplaintCasesMiniAppApi = {
      async postJson(path) {
        if (path === 'bootstrap/') return { data: {
          actor: { name: 'Training HB', role: 'HB_STAFF', capabilities: ['complaint.queue.view', 'complaint.case.close', 'complaint.case.comment'] },
          counts: { pending: 1, resolved: 0, total: 1 }, branches: [], categories: [], category_catalogue: [],
          voice_input: { enabled: true, fields: ['complaint_resolution_comment', 'complaint_resolution_note'] },
        } };
        if (path === 'cases/') return { cases: [{ ...item }], pagination: { page: 1, pages: 1, total: 1 }, start_index: 0 };
        return { case: { ...item } };
      },
      async postForm(path, data) {
        window.__commentWrites.push({ path, text: data.get('comment_text'), revision: data.get('expected_revision') });
        item.revision++; item.hb_comment_count++;
        item.resolution_comments.unshift({ note: data.get('comment_text'), updated_by: 'Training HB', created_at: '02-Oct-2026 14:35', action: 'commented' });
        item.updates.unshift({note:data.get('comment_text'), updated_by:'Training HB', created_at:'02-Oct-2026 14:35', action:'commented', status:'Open', actor_affiliation:'HB'});
        return { ok: true, case: { ...item }, message: 'Comment saved.' };
      },
    };
  }, initData);
  await page.addScriptTag({ path: asset('complaint_cases.js') });
  await expect(page.locator('#caseList a[href="tel:+254700000000"]')).toBeVisible();
  await page.locator('#caseList .case-row').click();
  await expect(page.locator('#detailIdentifiers a[href="tel:+254700000000"]')).toBeVisible();
  await expect(page.locator('#detailSync')).toContainText('Not Applicable');
  // Icon and number share a left inset and stay vertically centred beside the dialler.
  for (const width of [320, 390, 768]) {
    await page.setViewportSize({ width, height: 800 });
    for (const id of ['123456', '12345678']) {
      const offset = await page.locator('#detailIdentifiers > span').last().evaluate((badge, value) => {
        badge.lastElementChild.textContent = value;
        const range = document.createRange(); range.selectNodeContents(badge.lastElementChild);
        const box = badge.getBoundingClientRect(), text = range.getBoundingClientRect();
        const icon = badge.querySelector('svg').getBoundingClientRect();
        return { gap: text.left - icon.right, inset: icon.left - box.left,
          y: Math.abs(text.y + text.height / 2 - box.y - box.height / 2) };
      }, id);
      expect(offset.gap).toBeGreaterThan(0);
      expect(offset.inset).toBeGreaterThan(0);
      expect(offset.inset).toBeLessThanOrEqual(12);
      expect(offset.y).toBeLessThanOrEqual(2);
    }
  }
  await page.setViewportSize({ width: 320, height: 800 });
  await expect(page.locator('#commentForm')).toBeHidden();
  await page.locator('#commentTab').click();
  await expect(page.locator('#commentForm')).toBeVisible();
  await expect(page.locator('#commentForm h2')).toHaveText('Add Comment');
  await expect(page.locator('#commentHelp')).toHaveText('Comments do not close the complaint.');
  await expect(page.locator('#resolveForm')).not.toContainText('One audited action');
  await expect(page.locator('#detailSource')).toBeHidden();
  await expect(page.locator('#commentsPanel, #previousResolution')).toHaveCount(0);
  await expect(page.locator('#resolveForm')).toBeHidden();
  await expect(page.locator('[data-voice-field="complaint_resolution_comment"] .voice-input')).toBeVisible();
  await page.locator('#resolveTab').click();
  await page.locator('#complaintResolutionNote').fill('Unfinished resolution draft');
  await page.locator('#commentTab').click();
  await page.locator('#complaintResolutionComment').fill('Technician will visit tomorrow.');
  await page.evaluate(()=>window.__haptics=[]);
  await page.locator('#commentForm button[type="submit"]').click();
  await expect(page.locator('#activityList')).toContainText('Technician will visit tomorrow.');
  expect(await page.evaluate(()=>window.__haptics)).toEqual(['success']);
  await expect(page.locator('#activityList .history-affiliation')).toHaveText(['HB', 'JBL']);
  const badgeColors = await page.locator('#activityList .history-affiliation').evaluateAll(nodes => nodes.map(node => {
    const rgb = getComputedStyle(node).color.match(/\d+/g).map(Number);
    return { red: rgb[0], green: rgb[1] };
  }));
  expect(badgeColors[0].red).toBeGreaterThan(badgeColors[0].green);
  expect(badgeColors[1].green).toBeGreaterThan(badgeColors[1].red);
  await expect(page.locator('#activityList .history-item').filter({hasText:'Technician will visit tomorrow.'})).toHaveCount(1);
  await expect(page.locator('#detailStatus')).toHaveText('Opened');
  await expect(page.locator('#commentForm')).toBeHidden();
  await expect(page.locator('#complaintResolutionComment')).toHaveValue('');
  await page.locator('#resolveTab').click();
  await expect(page.locator('#complaintResolutionNote')).toHaveValue('Unfinished resolution draft');
  await page.locator('#commentTab').click();
  for (const width of [320, 360, 390, 430]) {
    await page.setViewportSize({ width, height: 800 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    const buttons = await page.locator('#hbActionTabs button').evaluateAll(nodes => nodes.map(node => node.getBoundingClientRect().width));
    expect(Math.abs(buttons[0] - buttons[1])).toBeLessThanOrEqual(1);
    await page.screenshot({ path: testInfo.outputPath(`hb-comments-${width}.png`), fullPage: true });
  }
  await page.screenshot({ path: testInfo.outputPath('hb-comments-mobile.png'), fullPage: true });
  await page.evaluate(() => document.documentElement.dataset.miniappColorScheme = 'dark');
  await expect(page.locator('#commentForm')).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath('hb-comments-dark.png'), fullPage: true, animations: 'disabled' });
  await page.setViewportSize({ width: 1280, height: 900 });
  await page.screenshot({ path: testInfo.outputPath('hb-comments-desktop.png'), fullPage: true });
  await page.locator('#detailBackBtn').click();
  await expect(page.locator('#caseList .hb-comment-count')).toHaveAttribute('aria-label', '1 comment');
  await page.screenshot({ path: testInfo.outputPath('hb-comment-queue.png'), fullPage: true });
  await page.evaluate(() => {
    window.__complaintFixture.updates = [
      {action:'updated',action_group:'one-edit',old_status:'Open',status:'Open',updated_by:'Training officer',actor_affiliation:'JBL',created_at:'05-Oct-2026 10:00',display_changes:[{field:'county_code',label:'County',old_value:'KE-21',new_value:'KE-22',old_display:'Murang’a',new_display:'Kiambu',previous_recorded:true}]},
      {action:'updated',action_group:'one-edit',old_status:'Open',status:'Open',updated_by:'Training officer',actor_affiliation:'JBL',created_at:'05-Oct-2026 10:00',display_changes:[{field:'village',label:'Village',old_value:'Old village',new_value:'New village',previous_recorded:true},{field:'priority',label:'Priority',old_value:'normal',new_value:'high',previous_recorded:true}]},
      {action:'commented',status:'Open',updated_by:'Training HB',actor_affiliation:'HB',created_at:'05-Oct-2026 09:00',note:'A technician is assigned.'},
      {action:'commented',status:'Open',updated_by:'Training HB',actor_affiliation:'HB',created_at:'05-Oct-2026 09:00',note:'The customer has been contacted.'},
      {action:'created',status:'Open',updated_by:'Training officer',actor_affiliation:'JBL',created_at:'02-Oct-2026 13:30',note:'Complaint recorded.',changes:[{field:'priority',label:'Priority',new_value:'normal',previous_recorded:false}]},
    ];
  });
  await page.locator('#caseList .case-row').click();
  await expect(page.locator('#activityList .history-item')).toHaveCount(4);
  await expect(page.locator('#activityList')).toContainText('County: Murang’a → Kiambu');
  await expect(page.locator('#activityList')).not.toContainText('KE-21');
  await expect(page.locator('#activityList')).not.toContainText('Priority');
  await expect(page.locator('#activityList')).not.toContainText('Complaint recorded.');
  await expect(page.locator('#activityList .history-heading').filter({hasText:'Complaint recorded by'})).toHaveCount(1);
  await expect(page.locator('#activityList .history-heading').filter({hasText:'Updated by'})).toHaveCount(1);
  const older = page.getByRole('button',{name:'View previous comments (1)'});
  await expect(page.getByText('The customer has been contacted.',{exact:true})).toBeHidden();
  await older.click();
  await expect(page.getByText('The customer has been contacted.',{exact:true})).toBeVisible();
  await expect(page.locator('#activityList .history-heading').filter({hasText:'Comment by'})).toHaveCount(2);
  await page.setViewportSize({width:320,height:800});
  await page.locator('#activityList').scrollIntoViewIfNeeded();
  await page.screenshot({path:testInfo.outputPath('compact-readable-history-320.png'),fullPage:true});
  expect(await page.evaluate(() => window.__commentWrites)).toHaveLength(1);
  expect(errors).toEqual([]);
});
