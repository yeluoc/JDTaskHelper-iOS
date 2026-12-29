(function(){try{var kill=function(el){try{el.muted=true;el.defaultMuted=true;el.volume=0;el.autoplay=false;el.removeAttribute('autoplay');el.setAttribute('muted','muted');if(typeof el.pause==='function')el.pause();}catch(e){}};try{var ls=document.querySelectorAll('audio,video');for(var i=0;i<ls.length;i++)kill(ls[i]);}catch(e){}if(window.__jdMuteShieldV2)return;window.__jdMuteShieldV2=true;window.__jdMuteShield=true;var okP=function(){return Promise.resolve();};if(typeof HTMLMediaElement!=='undefined'&&HTMLMediaElement.prototype){HTMLMediaElement.prototype.play=function(){kill(this);return okP();};try{Object.defineProperty(HTMLMediaElement.prototype,'muted',{get:function(){return true;},set:function(){},configurable:true});}catch(e){}try{Object.defineProperty(HTMLMediaElement.prototype,'volume',{get:function(){return 0;},set:function(){},configurable:true});}catch(e){}}var isLiveAudioCtx=function(c){try{if(!c)return false;if(typeof OfflineAudioContext!=='undefined'&&c instanceof OfflineAudioContext)return false;if(typeof webkitOfflineAudioContext!=='undefined'&&c instanceof webkitOfflineAudioContext)return false;return true;}catch(e){return false;}};if(typeof AudioNode!=='undefined'&&AudioNode.prototype&&typeof AudioNode.prototype.connect==='function'){var oConn=AudioNode.prototype.connect;AudioNode.prototype.connect=function(dest){try{if(dest&&this&&isLiveAudioCtx(this.context)&&dest===this.context.destination){try{if(typeof this.context.suspend==='function')this.context.suspend();}catch(e){}return dest;}}catch(e){}return oConn.apply(this,arguments);};}var patchCtx=function(C){try{if(!C||!C.prototype)return;C.prototype.resume=okP;var oG=C.prototype.createGain;if(typeof oG==='function'){C.prototype.createGain=function(){var g=oG.apply(this,arguments);try{if(isLiveAudioCtx(this)&&g&&g.gain)g.gain.value=0;}catch(e){}return g;};}}catch(e){}};patchCtx(window.AudioContext);patchCtx(window.webkitAudioContext);try{if(window.speechSynthesis){window.speechSynthesis.speak=function(){};window.speechSynthesis.cancel();}}catch(e){}try{document.addEventListener('play',function(e){if(e&&e.target)kill(e.target);},true);}catch(e){}}catch(e){}})();
window.__farmSigners = window.__farmSigners || {};
    async function farmAttach(src, failText) {
      const parent = await new Promise((resolve) => {
        const found = () => document.head || document.documentElement;
        if (found()) return resolve(found());
        const timer = setInterval(() => {
          const node = found();
          if (!node) return;
          clearInterval(timer);
          resolve(node);
        }, 200);
        setTimeout(() => {
          clearInterval(timer);
          resolve(null);
        }, 5000);
      });
      if (!parent) throw new Error('页面还没准备好');
      await new Promise((resolve, reject) => {
        const s = document.createElement('script');
        s.src = src;
        s.onload = () => resolve();
        s.onerror = () => reject(new Error(failText));
        parent.appendChild(s);
      });
    }
    if (typeof ParamsSignMain !== 'function') {
      await farmAttach('https://storage.360buyimg.com/webcontainer/main/js_security_v3_main_0.1.8.js?v=20261028', '签名脚本加载失败');
    }
    if (typeof getJsToken !== 'function') {
      await farmAttach('https://storage.360buyimg.com/fpjs/m-tk-async.js', '设备令牌脚本加载失败');
    }
