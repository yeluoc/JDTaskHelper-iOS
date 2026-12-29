const input = __ARG__;
for (const part of String(input.cookie || '').split(';')) {
  const item = part.trim();
  if (!item || item.indexOf('=') < 0) continue;
  document.cookie = item + '; path=/; domain=.jd.com; Secure';
}
if (typeof window.__farmNativeFetch !== 'function') {
  try {
    const frame = document.createElement('iframe');
    frame.setAttribute('style', 'display:none');
    (document.documentElement || document.body).appendChild(frame);
    window.__farmNativeFetch = frame.contentWindow.fetch.bind(frame.contentWindow);
  } catch (err) {
    window.__farmNativeFetch = window.fetch.bind(window);
  }
}
const method = input.method === 'GET' ? 'GET' : 'POST';
const params = new URLSearchParams(input.form || {});
const url = method === 'GET'
  ? input.url + (String(input.url).indexOf('?') >= 0 ? '&' : '?') + params.toString()
  : input.url;
const init = {
  method,
  credentials: 'include',
  headers: {
    'Accept': 'application/json, text/plain, */*',
  },
};
if (typeof AbortSignal !== "undefined" && AbortSignal.timeout) {
  init.signal = AbortSignal.timeout(20000);
}
// 金融网关的跨域预检不放行 request-from，带上会直接 Failed to fetch。
if (url.indexOf('https://api.m.jd.com/') === 0) {
  init.headers['request-from'] = 'native';
}
if (method === 'POST' && input.raw) {
  init.headers['Content-Type'] = 'text/plain;charset=UTF-8';
  init.body = input.raw;
} else if (method === 'POST') {
  init.headers['Content-Type'] = 'application/x-www-form-urlencoded';
  init.body = params;
}
let resp;
try {
  resp = await window.__farmNativeFetch(url, init);
} catch (err) {
  throw new Error('页面请求失败: ' + (err && err.message ? err.message : err));
}
return {
  status: resp.status,
  wl: resp.headers.get('x-api-wl-message'),
  text: await resp.text(),
};