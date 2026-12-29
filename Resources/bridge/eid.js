const deadline = Date.now() + 20000;
let note = '';
while (Date.now() < deadline) {
  const token = await new Promise((resolve) => {
    if (typeof getJsToken !== 'function') {
      note = 'getJsToken 不存在';
      resolve('');
      return;
    }
    const timer = setTimeout(() => {
      note = 'getJsToken 超时';
      resolve('');
    }, 8000);
    try {
      getJsToken(function (res) {
        clearTimeout(timer);
        const value = (res && res.jsToken) || '';
        if (!value) {
          const brief = {};
          if (res && typeof res === 'object') {
            for (const key of Object.keys(res)) {
              if (key === 'jsToken' || key === 'token' || key === 'eid') continue;
              const item = res[key];
              brief[key] = typeof item === 'string' ? item.slice(0, 80) : item;
            }
          }
          note = JSON.stringify(brief).slice(0, 180);
        }
        resolve(value);
      }, 6000);
    } catch (err) {
      clearTimeout(timer);
      note = String(err && err.message ? err.message : err);
      resolve('');
    }
  });
  if (token) return token;
  await new Promise((r) => setTimeout(r, 500));
}
return note ? ('__empty__' + note) : '';