const href = location.href || '';
const matched = href.match(/\/active\/([A-Za-z0-9]+)\/index\.html/);
return {
  href,
  title: document.title || '',
  actId: window.jdUnionGetCouponlayer_actId || (matched ? matched[1] : ''),
};