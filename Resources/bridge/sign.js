const input = __ARG__;
const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(input.body));
const hex = [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
if (!window.__farmSigners) window.__farmSigners = {};
if (!window.__farmSigners[input.appId]) {
  window.__farmSigners[input.appId] = new ParamsSignMain({
    appId: input.appId,
    debug: false,
    preRequest: false,
  });
}
const signer = window.__farmSigners[input.appId];
const params = {
  functionId: input.functionId,
  appid: input.appid,
  body: hex,
};
if (input.client) params.client = input.client;
if (input.clientVersion) params.clientVersion = input.clientVersion;
if (input.t) params.t = input.t;
let signed = await signer.sign(params);
for (let i = 0; i < 20; i++) {
  const tk = String(signed && signed.h5st || '').split(';')[3] || '';
  if (tk.startsWith('tk03')) break;
  await new Promise((r) => setTimeout(r, 300));
  signed = await signer.sign(params);
}
const h5st = (signed && signed.h5st) || '';
if (!h5st || String(h5st).split(';')[5] !== '5.3') {
  throw new Error('浏览器没有返回 h5st 5.3: ' + JSON.stringify(signed || {}).slice(0, 200));
}
return h5st;