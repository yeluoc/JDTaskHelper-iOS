const width = (document.body && document.body.clientWidth) || window.innerWidth || 440;
const height = (document.body && document.body.clientHeight) || window.innerHeight || 900;
return Math.round(width) + '*' + Math.round(height);