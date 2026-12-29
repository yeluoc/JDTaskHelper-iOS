if (typeof AAR2 !== 'function') {
  await new Promise((resolve, reject) => {
    const s = document.createElement('script');
    s.src = 'https://jrsecstatic.jdpay.com/jr-sec-dev-static/aar2-2.1.0.min.js';
    s.onload = () => resolve();
    s.onerror = () => reject(new Error('金融签名脚本加载失败'));
    (document.head || document.documentElement).appendChild(s);
  });
}
const signer = new AAR2();
const nonce = signer.nonce();
const signData = __PAYLOAD__;
const text = JSON.stringify(signData);
const signature = signer.sign(text, nonce);
if (!signature) throw new Error('金融签名是空的');
return { nonce: String(nonce), signData: text, signature: String(signature) };