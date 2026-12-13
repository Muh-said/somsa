/**
 * Ur Somsa: buyurtmalarni Google Sheet'ga yozuvchi skript (kalitsiz usul).
 * Sheet'da: Kengaytmalar (Extensions) -> Apps Script -> shu kodni qo'ying.
 * Pastdagi SECRET ni o'zingiz o'ylab topgan uzun so'zga almashtiring va
 * xuddi shuni .env dagi SHEET_WEBHOOK_SECRET ga yozing.
 */
const SECRET = 'BU-YERGA-UZUN-MAXFIY-SOZ-YOZING';

function doPost(e) {
  const lock = LockService.getScriptLock();
  try {
    const body = JSON.parse(e.postData.contents);
    if (!SECRET || SECRET.indexOf('BU-YERGA') === 0 || body.secret !== SECRET) {
      return reply_({ ok: false, error: 'unauthorized' });
    }
    lock.waitLock(20000);
    const ss = SpreadsheetApp.getActiveSpreadsheet();
    let added = 0, updated = 0;
    (body.items || []).forEach(function (item) {
      if (upsert_(ss, item)) { added++; } else { updated++; }
    });
    SpreadsheetApp.flush();
    return reply_({ ok: true, added: added, updated: updated });
  } catch (err) {
    return reply_({ ok: false, error: String(err) });
  } finally {
    try { lock.releaseLock(); } catch (ignored) {}
  }
}

/** Returns true if a new row was added, false if an existing row was updated. */
function upsert_(ss, item) {
  const headers = item.headers, row = item.row;
  const sheet = ss.getSheetByName(item.tab) || ss.insertSheet(item.tab);
  const width = headers.length;

  if (sheet.getLastRow() === 0) {
    sheet.getRange(1, 1, 1, width).setValues([headers]).setFontWeight('bold');
    sheet.setFrozenRows(1);
  } else if (sheet.getRange(1, width).getValue() !== headers[width - 1]) {
    sheet.getRange(1, width).setValue(headers[width - 1]).setFontWeight('bold');
  }

  const orderId = String(row[0]);
  const last = sheet.getLastRow();
  let found = 0;
  if (last > 1) {
    const ids = sheet.getRange(2, 1, last - 1, 1).getValues();
    for (let i = 0; i < ids.length; i++) {
      if (String(ids[i][0]) === orderId) { found = i + 2; break; }
    }
  }

  if (found) {                       // already there: only the payment label changes
    sheet.getRange(found, width).setNumberFormat('@').setValue(row[width - 1]);
    return false;
  }
  const target = last + 1;
  const range = sheet.getRange(target, 1, 1, width);
  // text stays text (ids like 1E123456, dates), numbers stay numbers
  range.setNumberFormats([row.map(function (v) { return typeof v === 'number' ? '#,##0' : '@'; })]);
  range.setValues([row]);
  return true;
}

function reply_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
