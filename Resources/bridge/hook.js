(function(){try{var kill=function(el){try{el.muted=true;el.defaultMuted=true;el.volume=0;el.autoplay=false;el.removeAttribute('autoplay');el.setAttribute('muted','muted');if(typeof el.pause==='function')el.pause();}catch(e){}};try{var ls=document.querySelectorAll('audio,video');for(var i=0;i<ls.length;i++)kill(ls[i]);}catch(e){}if(window.__jdMuteShieldV2)return;window.__jdMuteShieldV2=true;window.__jdMuteShield=true;var okP=function(){return Promise.resolve();};if(typeof HTMLMediaElement!=='undefined'&&HTMLMediaElement.prototype){HTMLMediaElement.prototype.play=function(){kill(this);return okP();};try{Object.defineProperty(HTMLMediaElement.prototype,'muted',{get:function(){return true;},set:function(){},configurable:true});}catch(e){}try{Object.defineProperty(HTMLMediaElement.prototype,'volume',{get:function(){return 0;},set:function(){},configurable:true});}catch(e){}}var isLiveAudioCtx=function(c){try{if(!c)return false;if(typeof OfflineAudioContext!=='undefined'&&c instanceof OfflineAudioContext)return false;if(typeof webkitOfflineAudioContext!=='undefined'&&c instanceof webkitOfflineAudioContext)return false;return true;}catch(e){return false;}};if(typeof AudioNode!=='undefined'&&AudioNode.prototype&&typeof AudioNode.prototype.connect==='function'){var oConn=AudioNode.prototype.connect;AudioNode.prototype.connect=function(dest){try{if(dest&&this&&isLiveAudioCtx(this.context)&&dest===this.context.destination){try{if(typeof this.context.suspend==='function')this.context.suspend();}catch(e){}return dest;}}catch(e){}return oConn.apply(this,arguments);};}var patchCtx=function(C){try{if(!C||!C.prototype)return;C.prototype.resume=okP;var oG=C.prototype.createGain;if(typeof oG==='function'){C.prototype.createGain=function(){var g=oG.apply(this,arguments);try{if(isLiveAudioCtx(this)&&g&&g.gain)g.gain.value=0;}catch(e){}return g;};}}catch(e){}};patchCtx(window.AudioContext);patchCtx(window.webkitAudioContext);try{if(window.speechSynthesis){window.speechSynthesis.speak=function(){};window.speechSynthesis.cancel();}}catch(e){}try{document.addEventListener('play',function(e){if(e&&e.target)kill(e.target);},true);}catch(e){}}catch(e){}})();

(function () {
  try {
    if (window.__jdSniffHooked) return;
    window.__jdSniffHooked = true;
    window.__jdSniff = window.__jdSniff || [];
    function pushRow(row) {
      try {
        window.__jdSniff.push(row);
        if (window.__jdSniff.length > 60) window.__jdSniff.shift();
      } catch (e) {}
    }
    var of = window.fetch;
    if (typeof of === 'function') {
      window.fetch = function () {
        var args = arguments;
        var p = of.apply(this, args);
        try {
          p.then(function (resp) {
            try {
              var url = resp.url || '';
              var method = (init_method(args) || 'GET');
              resp.clone().text().then(function (t) {
                pushRow({ url: url, method: method, status: resp.status || 0, text: String(t || '').slice(0, 300000) });
              });
            } catch (e) {}
          });
        } catch (e) {}
        return p;
      };
    }
    function init_method(a) {
      try { if (a && a[1] && a[1].method) return String(a[1].method).toUpperCase(); } catch (e) {}
      return '';
    }
    var xo = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function (m, u) {
      this.__jdU = u; this.__jdM = m;
      return xo.apply(this, arguments);
    };
    var xs = XMLHttpRequest.prototype.send;
    XMLHttpRequest.prototype.send = function () {
      var x = this;
      x.addEventListener('loadend', function () {
        try {
          var t = '';
          try { if (!x.responseType || x.responseType === 'text') t = x.responseText || ''; } catch (e) {}
          pushRow({ url: String(x.__jdU || ''), method: String(x.__jdM || 'GET'), status: x.status || 0, text: String(t).slice(0, 300000) });
        } catch (e) {}
      });
      return xs.apply(this, arguments);
    };
    try {
      var ow = window.open;
      window.open = function () { return null; };
    } catch (e) {}
  } catch (e) {}
})();
