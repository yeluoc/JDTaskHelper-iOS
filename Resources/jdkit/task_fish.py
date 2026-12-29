# -*- coding: utf-8 -*-
"""京东金融捕鱼游戏。导入名是 task_fish。

京融捕鱼（打鱼、任务、补能量、道具）和捕鱼助力（邀请码、助力）共用这个客户端。
流程说明见 jd_jrby.py 文件头。请求基础见 task_finance.py。
"""

import re
import time
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, unquote, urlsplit

from account_common import carried_extra, keep_extra, pause, save_script_earnings
from edge_bridge import ApiError, H5stError
from task_common import compact, float_int
from task_finance import GW, FINANCE_VERSION, FinanceClient, bean_count, short_eid, token_fp, unwrap_login

PAGE = (
    "https://u.jr.jd.com/uc-fe-wxgrowing/catch-fish/index/"
    "?jdjrOrientation=landscape&jrcontainer=h5&jrlogin=true&channel=table"
)
FISH = "https://u.jr.jd.com/uc-fe-wxgrowing/catch-fish/index/"
FISSION_CODE = "20230816150Q0dyd"
MK = "/gw2/generic/mkWeapons/h5/m/"

# 一池大约要打几分钟。只在页面能量打到 0 时停，进度暂时不涨也继续开炮。
FISH_POLL_SECONDS = 8
POOL_LIMIT_SECONDS = 12 * 60
LINK_WAIT_SECONDS = 90
FIRE_PARAM_WAIT_SECONDS = 30
PROP_GAP_SECONDS = 20
GAME_READY_SECONDS = 30
CONSUME_FULL = 200
# 补能量任务做完一次，炮台加这些能量。桌面进入是另一笔。
REFILL_ENERGY = 20
DESKTOP_ENERGY = 10

# 炮台和道具数量都在捕鱼页里。页面推送的新道具会写回这些数量。
GAME_PAGE = r"""
(() => {
  const scene = window.cc && cc.director && cc.director.getScene && cc.director.getScene();
  if (!scene) {
    let webgl = false;
    try {
      const probe = document.createElement("canvas");
      webgl = !!(probe.getContext("webgl") || probe.getContext("experimental-webgl"));
    } catch (err) {}
    if (!window.cc) return { ok: false, reason: "捕鱼引擎还没加载", seen: false, stock: [] };
    if (!webgl) return { ok: false, reason: "捕鱼场景还没打开，浏览器没有 WebGL", seen: false, stock: [] };
    return { ok: false, reason: "捕鱼场景还没打开", seen: false, stock: [] };
  }
  let shooter = null;
  let tools = null;
  const stack = [scene];
  while (stack.length) {
    const node = stack.pop();
    const comps = node._components || [];
    for (let i = 0; i < comps.length; i++) {
      const comp = comps[i];
      if (!comp) continue;
      if (!shooter && typeof comp.shoot === "function" && Object.prototype.hasOwnProperty.call(comp, "autoShoot")) shooter = comp;
      if (!tools && typeof comp.getUseCount === "function" && typeof comp.checkUseTools === "function") tools = comp;
    }
    const children = node.children || [];
    for (let j = 0; j < children.length; j++) stack.push(children[j]);
  }
  const stock = [];
  if (tools) {
    [1, 3, 2].forEach((type) => {
      let count = 0;
      let busy = false;
      try { count = Number(tools.getUseCount(type)) || 0; } catch (err) {}
      try {
        const item = tools.getComponent(type);
        busy = !!(item && item.isCD);
      } catch (err) {}
      stock.push({ type, count, busy });
    });
  }
  return { scene, shooter, tools, stock, seen: !!tools };
})()
"""

# 炮台自己的自动开炮会把初始能量 -1 当成已经打空。
# 长连接没进房时不发炮。房间回包之前开炮会回 1004 非法参数。
# 子弹单独补，避免一发请求打成两发被防重。能量以页面上的耐久为准。
# 青龙经常没有 WebGL，Cocos 场景起不来。开炮走页面上的 attack，不依赖炮台。
GAME_AUTO = r"""
(() => {
  const page = __PAGE__;
  try { if (window.cc && cc.director) cc.director.resume(); } catch (err) {}
  if (page.shooter) page.shooter.autoShoot = false;
  const box = window.__jrbyPoints || (window.__jrbyPoints = {
    gain: 0, pending: [], energy: null, known: false, total: 0, lastError: "",
    room: false, sent: 0, acks: 0, lastAward: "",
  });
  const readEnergy = () => {
    try {
      const req = window.__require;
      if (typeof req !== "function") return null;
      const mod = req("MyGlobal");
      const game = mod && (mod.default || mod);
      const value = parseFloat(game && game.endurance);
      return isNaN(value) ? null : value;
    } catch (err) {
      return null;
    }
  };
  const applyEnergy = (raw) => {
    const value = parseFloat(raw);
    if (isNaN(value) || value < 0) return;
    // 补上的能量要等下一发成功开炮再被回包改写。失败包里的 0 不能把刚补上的清掉。
    if (value <= 0 && (box.okAcks || 0) <= (box.floorAcks || 0) && (box.floor || 0) > 0) return;
    box.energy = value;
    box.known = true;
    try {
      const mod = window.__require("MyGlobal");
      const game = mod && (mod.default || mod);
      if (game) game.endurance = value;
    } catch (err) {}
  };
  const syncEnergy = () => {
    const live = readEnergy();
    if (live != null && live >= 0) applyEnergy(live);
  };
  if (!window.__jrbyPointHook && window._event && window._event.addEvent) {
    window.__jrbyPointHook = true;
    const takeEnergy = (body) => {
      if (!body || typeof body !== "object") return;
      const battery = body.initBattery || {};
      const energy = battery.endurance != null ? battery.endurance : body.endurance;
      applyEnergy(energy);
      const coins = body.userInfo && body.userInfo.coins != null ? body.userInfo.coins : body.coins;
      const total = parseInt(coins, 10);
      if (!isNaN(total)) box.total = total;
    };
    const takeGain = (body) => {
      const amount = parseInt(body && body.amount, 10) || 0;
      const kind = body && body.type != null ? String(body.type) : "";
      // type 1 是游戏币。type 2 是宝箱，积分在窗口回包的 boxAward 里。
      if (kind === "1" && amount > 0) box.coinDrop = (box.coinDrop || 0) + amount;
      if (kind !== "1" && kind !== "2" && amount > 0 && amount <= 3000) {
        box.gain += amount;
        box.pending.push(amount);
      }
      takeEnergy(body || {});
    };
    window._event.addEvent("initGame", (ev) => takeEnergy(ev && ev.selfParame));
    window._event.addEvent("asyncAttack", (ev) => takeEnergy(ev && ev.selfParame));
    window._event.addEvent("fishDie", (ev) => takeGain(ev && ev.selfParame));
    window._event.addEvent("fishDie2", (ev) => takeGain(ev && ev.selfParame));
  }
  if (!window.__jrbyFire) {
    if (window._event && window._event.emitEvent && !window.__jrbyEmit) {
      window.__jrbyEmit = window._event.emitEvent.bind(window._event);
      window.__jrbySkipAttack = 0;
      window._event.emitEvent = (name, payload) => {
        if (name === "attack" && window.__jrbySkipAttack > 0) {
          window.__jrbySkipAttack -= 1;
          return;
        }
        return window.__jrbyEmit(name, payload);
      };
    }
    const fishVm = () => {
      if (window.__jrbyVm && window.__jrbyVm.initMt) return window.__jrbyVm;
      const roots = [];
      const app = document.getElementById("app");
      if (app && app.__vue__) roots.push(app.__vue__);
      let node = document.getElementById("GameCanvas");
      while (node) {
        if (node.__vue__) roots.push(node.__vue__);
        node = node.parentElement;
      }
      let found = null;
      const walk = (vm, depth) => {
        if (!vm || found || depth > 12) return;
        if (typeof vm.initMt === "function" && typeof vm.connectWs === "function") {
          found = vm;
          return;
        }
        const kids = vm.$children || [];
        for (let i = 0; i < kids.length; i++) walk(kids[i], depth + 1);
      };
      for (let i = 0; i < roots.length && !found; i++) walk(roots[i], 0);
      if (found) window.__jrbyVm = found;
      return found;
    };
    const linkText = (client) => {
      if (typeof window.MqttClientSdk === "undefined") return "长连接脚本没装上";
      if (!client) return "长连接还没创建";
      if (document.hidden) return "页面被挡住了";
      if (client.connecting || client.startTimering) return "长连接还在连";
      return "长连接还没连上";
    };
    const watch = () => {
      const client = window.MqttClientSdk && window.MqttClientSdk.mqttClient;
      if (!client) return null;
      if (!client.__jrbyFail && typeof client.onFailure === "function") {
        client.__jrbyFail = true;
        const orig = client.onFailure.bind(client);
        client.onFailure = function () {
          client.connecting = false;
          return orig();
        };
      }
      if (client.__jrbyWatch) return client;
      try {
      client.on("onMessage", (text, _msg, topic) => {
        box.linked = true;
        let msg = {};
        try { msg = JSON.parse(text) || {}; } catch (err) { return; }
        const body = msg.body || {};
        if (topic === "/fish/refresh/fish") {
          const rows = Array.isArray(body.data) ? body.data : [];
          const ids = [];
          rows.forEach((row) => {
            if (row && row.fid != null) ids.push(row.fid);
          });
          if (ids.length) box.fish = ids;
        }
        if (topic === "/fish/refresh/window") {
          box.room = true;
          const data = body.data || {};
          const battery = data.initBattery || {};
          if (battery.endurance != null) applyEnergy(battery.endurance);
          if (battery.list || battery.current || battery.release) {
            box.battery = battery;
            if (!box.gunLevel && battery.current) {
              const raw = parseInt(battery.current, 10) || 0;
              box.gunLevel = raw >= 15 ? raw - 14 : raw;
            }
          }
          const info = data.userInfo || {};
          const purse = parseInt(info.coins, 10);
          if (!isNaN(purse)) {
            box.total = purse;
            if (box.purse == null || box.needCoin) {
              box.purse = purse;
              try {
                const mod = window.__require("MyGlobal");
                const game = mod && (mod.default || mod);
                if (game) game.hasGold = purse;
              } catch (err) {}
            }
          }
          if (Array.isArray(data.userPropsInfo)) box.props = data.userPropsInfo;
          if (data.loginAward) box.loginAward = data.loginAward;
          if (data.supplement && typeof data.supplement === "object") box.supplement = data.supplement;
          if (data.boxWill) box.lastAward = "";
          const award = data.boxAward;
          if (award && typeof award === "object") {
            const awardType = String(award.type || "");
            const awardName = String(award.name || "");
            const awardAmount = parseInt(award.amount, 10) || 0;
            const sign = awardType + "|" + awardName + "|" + awardAmount;
            if ((awardType === "SCORE" || awardName.indexOf("积分") >= 0) && awardAmount > 0 && awardAmount <= 3000 && sign !== box.lastAward) {
              box.lastAward = sign;
              box.gain += awardAmount;
              box.pending.push(awardAmount);
            }
          }
          if (box.lastError.indexOf("长连接") === 0 || box.lastError === "页面被挡住了" || box.lastError === "还没进房间") box.lastError = "";
        }
        if (topic === "/fish/action/fire") {
          box.acks += 1;
          const code = String(body.code || "");
          const data = body.data || {};
          const raw = data.endurance != null ? data.endurance : (data.initBattery || {}).endurance;
          if (code === "0000") {
            box.okAcks = (box.okAcks || 0) + 1;
            box.nextShot = 0;
            if (box.okAcks > (box.floorAcks || 0)) box.floor = 0;
            if (raw != null) applyEnergy(raw);
          }
          const left = parseInt(data.coins, 10);
          if (!isNaN(left)) {
            box.firedAt = Date.now();
            box.purse = left;
            try {
              const mod = window.__require("MyGlobal");
              const game = mod && (mod.default || mod);
              if (game) game.hasGold = left;
            } catch (err) {}
          }
          const gunInfo = () => {
            let game = null;
            try {
              const mod = window.__require("MyGlobal");
              game = mod && (mod.default || mod);
            } catch (err) {}
            const battery = box.battery || {};
            const release = parseInt((game && game.release) || battery.release, 10) || 0;
            const unlocked = release >= 15 ? release - 14 : release;
            return { game: game, release: release, unlocked: unlocked };
          };
          const switchGun = (level) => {
            const info = gunInfo();
            const cap = info.unlocked || level;
            const next = Math.max(1, Math.min(level, cap));
            if (next === box.gunLevel) {
              if (next <= 1) box.needCoin = true;
              return false;
            }
            const opt = next + (info.release >= 15 ? 14 : 0);
            const emit = window.__jrbyEmit || (window._event && window._event.emitEvent && window._event.emitEvent.bind(window._event));
            if (!emit) return false;
            emit("changeGun", { opt: opt });
            box.gunLevel = next;
            box.gun = opt;
            box.needCoin = false;
            if (info.game) info.game.weaponLevel = opt;
            (box.gunLog || (box.gunLog = [])).push(next);
            return true;
          };
          if (code === "0000") {
            box.stepAt = 0;
            box.needCoin = false;
            if (!page.shooter) {
              const ids = box.fish || [];
              const fid = ids.length ? ids.shift() : null;
              if (fid != null && window.__jrbyEmit) {
                const level = box.gun || box.gunLevel || 1;
                window.__jrbyEmit("hit", { fid: fid, level: level });
              }
            }
            if (box.lastError.indexOf("开炮没有回包") === 0 || box.lastError.indexOf("开炮失败") === 0) box.lastError = "";
            return;
          }
          const tip = String(body.msg || body.message || body.resultMsg || "").slice(0, 40);
          box.lastError = "开炮失败 " + code + (tip ? " " + tip : "");
          if (code === "1004") box.nextShot = Date.now() + 3000;
          if (code === "1007" || tip.indexOf("余额不足") >= 0) {
            const now = Date.now();
            if (!box.stepAt || now - box.stepAt > 1500) {
              box.stepAt = now;
              let level = box.gunLevel || 0;
              if (!level) {
                const info = gunInfo();
                level = info.unlocked || 2;
              }
              if (level <= 1) box.needCoin = true;
              else {
                switchGun(level - 1);
                box.capUntil = now + 20000;
                box.okShots = 0;
              }
            }
          }
        }
      });
      client.on("onSuccess", () => {
        box.linked = true;
        if (box.lastError.indexOf("长连接") === 0 || box.lastError === "页面被挡住了") box.lastError = "";
      });
      client.__jrbyWatch = true;
      } catch (err) {
        box.lastError = String(err && err.message ? err.message : err).slice(0, 80);
      }
      return client;
    };
    window.__jrbyFire = setInterval(() => {
      try { cc.director.resume(); } catch (err) {}
      syncEnergy();
      if (window.__jrbyHold) return;
      const client = watch();
      const up = !!(client && client.isConnected && client.isConnected()
        && !client.connecting && !client.disconnecting && !client.startTimering);
      if (!up) {
        const now = Date.now();
        if (!box.nextKick || now > box.nextKick) {
          box.nextKick = now + 3000;
          const vm = fishVm();
          try {
            if (vm && vm.initMt && (!client || !client.host) && !box.booting) {
              box.booting = true;
              const done = () => { box.booting = false; };
              Promise.resolve(vm.initMt()).then(done, done);
              setTimeout(done, 8000);
            } else if (vm && vm.connectGameCondition < 3) {
              vm.connectGame();
            } else if (client && !client.connecting && !client.startTimering && client.connect) {
              client.connect();
            } else if (client && client.connecting && client.connect) {
              if (!box.stuckAt) box.stuckAt = now;
              else if (now - box.stuckAt > 15000) {
                client.connecting = false;
                box.stuckAt = now;
                client.connect();
              }
            }
          } catch (err) {
            box.lastError = String(err && err.message ? err.message : err).slice(0, 80);
          }
        }
        const waiting = linkText(client);
        if (!box.lastError || box.lastError.indexOf("长连接") === 0 || box.lastError === "页面被挡住了") {
          box.lastError = waiting;
        }
        return;
      }
      if (box.lastError.indexOf("长连接") === 0 || box.lastError === "页面被挡住了") box.lastError = "";
      if (!box.room) {
        if (!box.upSince) box.upSince = Date.now();
        if (!box.nextRoom || Date.now() > box.nextRoom) {
          box.nextRoom = Date.now() + 3000;
          try {
            client.enterRoom("/fish/refresh/fish");
            client.enterRoom("/fish/refresh/window");
          } catch (err) {}
        }
        if (!box.lastError || box.lastError.indexOf("长连接") === 0 || box.lastError === "页面被挡住了") {
          box.lastError = "还没进房间";
        }
        return;
      }
      if (box.lastError === "还没进房间") box.lastError = "";
      if (box.nextShot && Date.now() < box.nextShot) return;
      const affordShot = () => {
        let game = null;
        try {
          const mod = window.__require("MyGlobal");
          game = mod && (mod.default || mod);
        } catch (err) {}
        const battery = box.battery || {};
        const list = (game && game.towerList && game.towerList.length ? game.towerList : battery.list) || [];
        if (!list.length) return true;
        const gold = Number(game && game.hasGold != null ? game.hasGold : (box.purse || 0));
        if (isNaN(gold)) return true;
        const release = parseInt((game && game.release) || battery.release, 10) || 0;
        const unlocked = Math.max(1, Math.min(list.length, release >= 15 ? release - 14 : (release || list.length)));
        let best = 0;
        for (let i = unlocked; i >= 1; i--) {
          const cost = parseInt(list[i - 1] && list[i - 1].coins, 10);
          if (!isNaN(cost) && gold >= cost) { best = i; break; }
        }
        if (!best) {
          box.needCoin = true;
          if (!box.lastError || box.lastError.indexOf("1007") < 0) box.lastError = "开炮失败 1007 余额不足";
          return false;
        }
        box.needCoin = false;
        if (String(box.lastError).indexOf("1007") >= 0 || String(box.lastError).indexOf("余额不足") >= 0) box.lastError = "";
        const current = box.gunLevel || 0;
        if (best === current) return true;
        const opt = best + (release >= 15 ? 14 : 0);
        const emit = window.__jrbyEmit || (window._event && window._event.emitEvent && window._event.emitEvent.bind(window._event));
        if (!emit) return true;
        emit("changeGun", { opt: opt });
        box.gunLevel = best;
        box.gun = opt;
        if (game) game.weaponLevel = opt;
        (box.gunLog || (box.gunLog = [])).push(best);
        return false;
      };
      if (!affordShot()) return;
      const weapon = page.shooter && page.shooter.weapon;
      const angle = weapon && typeof weapon.angle === "number" ? weapon.angle : 90;
      if (page.shooter && window.cc && cc.director && cc.director.hasEventListener && cc.director.hasEventListener("shoot")) {
        window.__jrbySkipAttack = 1;
        try { cc.director.emit("shoot", angle); } catch (err) {
          box.spawnError = String(err && err.message ? err.message : err).slice(0, 80);
        }
        window.__jrbySkipAttack = 0;
      }
      try {
        if (window.__jrbyEmit) window.__jrbyEmit("attack");
        else if (window._event && window._event.emitEvent) window._event.emitEvent("attack");
        box.sent += 1;
      } catch (err) {
        box.lastError = String(err && err.message ? err.message : err).slice(0, 80);
      }
      if (!box.acks && box.sent >= 8 && !box.lastError) {
        box.lastError = box.spawnError ? "开炮没有回包 " + box.spawnError : "开炮没有回包";
      }
    }, 320);
  }
  return { ok: true };
})()
""".replace("__PAGE__", GAME_PAGE)

GAME_PULL = r"""
(() => {
  const box = window.__jrbyPoints || {};
  try {
    const req = window.__require;
    if (typeof req === "function") {
      const mod = req("MyGlobal");
      const game = mod && (mod.default || mod);
      const live = parseFloat(game && game.endurance);
      const hold = (box.okAcks || 0) <= (box.floorAcks || 0) && (box.floor || 0) > 0;
      if (!isNaN(live) && live >= 0 && !(live <= 0 && hold)) {
        box.energy = live;
        box.known = true;
      }
    }
  } catch (err) {}
  const linkText = () => {
    const client = window.MqttClientSdk && window.MqttClientSdk.mqttClient;
    if (typeof window.MqttClientSdk === "undefined") return "长连接脚本没装上";
    if (!client) return "长连接还没创建";
    let connected = false;
    try { connected = !!(client.isConnected && client.isConnected()); } catch (err) { return "长连接还没连上"; }
    if (connected && !client.connecting && !client.disconnecting && !client.startTimering) return "";
    if (document.hidden) return "页面被挡住了";
    if (client.connecting || client.startTimering) return "长连接还在连";
    return "长连接还没连上";
  };
  const pending = box.pending || [];
  box.pending = [];
  const coinDrop = box.coinDrop || 0;
  box.coinDrop = 0;
  const gunLog = box.gunLog || [];
  box.gunLog = [];
  const supplement = box.supplement || null;
  const loginAward = box.loginAward || 0;
  box.supplement = null;
  box.loginAward = 0;
  const link = linkText();
  let error = box.lastError || "";
  if (link && !error) error = link;
  if (!link && (error.indexOf("长连接") === 0 || error === "页面被挡住了")) error = "";
  return {
    pending: pending,
    gain: box.gain || 0,
    total: box.total || 0,
    coinDrop: coinDrop,
    purse: box.purse || 0,
    gunLog: gunLog,
    needCoin: !!box.needCoin,
    energy: box.energy == null ? null : box.energy,
    known: !!box.known,
    fresh: (box.okAcks || 0) > (box.roundAcks || 0),
    error: error,
    props: box.props || null,
    supplement: supplement,
    loginAward: loginAward,
  };
})()
"""

PROP_TYPES = (1, 3, 2)

def pin_of(cookie: str) -> str:
    for part in cookie.split(";"):
        item = part.strip()
        if item.startswith("pt_pin="):
            return unquote(item.split("=", 1)[1])
    return ""

def link_query(url: str) -> Dict[str, str]:
    query = parse_qs(urlsplit(url).query)
    return {key: values[0] for key, values in query.items() if values}

class FishClient(FinanceClient):
    def __init__(self, cookie: str, user_agent: str = "", retries: int = 3):
        super().__init__(
            cookie,
            PAGE,
            user_agent,
            retries,
            page_cookie=True,
            extra_env={"FARM_LANDSCAPE": "1", "FARM_WEBGL": "1"},
        )
        self.pin = pin_of(self.cookie)
        self._prop_stock: Optional[Dict[int, int]] = None
        self._prop_dead = set()
        self._prop_dirty = False
        self.points = int(carried_extra("points", 0) or 0)
        self._fire_error = ""
        self._shown_energy = None
        self._invite_seen = False
        self._invite_cumulative = 0
        self._consumed = 0
        self._shot_limited = False
        self._coins = 0
        self._coin_fail = ""
        self._bottom_claimed = False
        self._endurance_left: Optional[int] = None

    def browser_ua(self) -> str:
        """捕鱼页认 jdjr-app。商城 jdapp 的 UA 进不去房间，炮台也不会出来。"""
        if "jdjr-app" in self.user_agent.lower():
            return self.user_agent
        version = (self.profile.os_version or "18.5").replace(".", "_")
        if not re.fullmatch(r"\d+(?:_\d+){0,2}", version):
            version = "18_5"
        return (
            "Mozilla/5.0 (iPhone; CPU iPhone OS "
            + version
            + " like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
            + "Mobile/15E148/application=JDJR-App&clientType=ios&iosType=iphone"
            + "&clientVersion=8.2.90&HiClVersion=8.2.90"
        )

    def device_info(self) -> str:
        token = self.eid_token
        return compact({
            "eid": short_eid(token),
            "fp": token_fp(token),
            "sdkToken": self.wg_token,
            "token": self.wg_token,
            "os": self.os_name,
            "osv": self.profile.os_version,
        })

    def base(self) -> Dict[str, Any]:
        return {"clientType": "jdjr", "clientVersion": FINANCE_VERSION, "deviceInfo": self.device_info()}

    def parameters(self, click: str) -> Dict[str, str]:
        return {
            "pageUrl": FISH,
            "urlKey": FISH,
            "qdPageId": "8MQB",
            "mdClickId": "8MQB|" + click,
        }

    def call(self, name: str, body: Dict[str, Any], label: str) -> Dict[str, Any]:
        return unwrap_login(self.post(MK + name, body, label, stamp=True), label)

    def signed(self, name: str, body: Dict[str, Any], label: str) -> Dict[str, Any]:
        return unwrap_login(self.signed_post(MK + name, body, label, stamp=True), label)

    def award_beans(self, rows: Any) -> int:
        total = 0
        if not isinstance(rows, list):
            return 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            name = str(row.get("name") or row.get("awardName") or "")
            kind = str(row.get("type") or "")
            if kind == "JFA" or name == "京豆" or "京豆" in name:
                total += float_int(row.get("amount")) or bean_count(name)
        return total

    def desktop_energy(self) -> None:
        inner = self.signed(
            "awardReceive",
            {
                **self.base(),
                "type": 2,
                "parameters": self.parameters("137284"),
            },
            "桌面能量",
        )
        code = str(inner.get("code") or "")
        if code == "0000":
            self.grant_energy(DESKTOP_ENERGY)
            print("桌面进入：能量 x10")
            return
        if code == "1005":
            print("桌面进入：能量还够")
            return
        print(f"桌面进入：{inner.get('message') or code}")

    def claim_coin(self, kind: int) -> Dict[str, Any]:
        """type=3 是补币弹窗的领取，type=1 是登录送的 100 万捕鱼币。"""
        return self.signed(
            "awardReceive",
            {
                **self.base(),
                "type": kind,
                "parameters": self.parameters("137284"),
            },
            "领取游戏币",
        )

    def clear_fire_error(self) -> None:
        self._fire_error = ""
        try:
            self.bridge().eval_js(
                "(() => { const box = window.__jrbyPoints; "
                "if (box && String(box.lastError || '').indexOf('开炮失败') === 0) box.lastError = ''; "
                "return { ok: true }; })()"
            )
        except H5stError:
            pass

    def refill_coins(self) -> bool:
        """1 档也打不起时领赠送。入账只看炮台余额有没有变多。"""
        self.hold_fire(True)
        try:
            granted = self.claim_coin(3)
            if str(granted.get("code") or "") == "0000":
                return True
            granted = self.claim_coin(1)
            if str(granted.get("code") or "") == "0000":
                return True
            self._coin_fail = str(granted.get("message") or granted.get("code") or "没有可领")
            return False
        finally:
            self.hold_fire(False)

    def invite_code(self) -> str:
        info = self.call("queryInviterHelpInfo", self.base(), "邀请码")
        data = info.get("data") if isinstance(info.get("data"), dict) else {}
        return str(data.get("inviteCode") or "").strip()

    def assist(self, code: str) -> tuple:
        """返回 (ok|invalid|stop, 接口说明)。不打印。"""
        inner = self.signed(
            "completeFissionHelp4JKL",
            {
                **self.base(),
                "fissionCode": FISSION_CODE,
                "inviteCode": code,
            },
            "助力",
        )
        result = str(inner.get("code") or "")
        message = str(inner.get("message") or "")
        if result in {"", "0000", "0"}:
            return "ok", message
        text = message or result or "未成功"
        if any(word in message for word in ("无效", "不存在", "失效")):
            return "invalid", text
        return "stop", text

    def help_author(self) -> None:
        """每个账号先助力好友一次。没成功就继续后面的任务。"""
        from author_tasks import author_code, author_open, note_author_assist

        if not author_open("京融捕鱼", True):
            return
        try:
            status, message = self.assist(author_code())
        except (ApiError, H5stError) as exc:
            print(f"助力 好友：{exc}")
            note_author_assist("京融捕鱼", self.pin, "fail", str(exc))
            return
        if status == "ok":
            print("助力 好友：已完成")
            note_author_assist("京融捕鱼", self.pin, "ok", message or "已完成")
            return
        print(f"助力 好友：{message or '未成功'}")
        note_author_assist("京融捕鱼", self.pin, status, message or "未成功")

    def sign_week(self) -> None:
        inner = self.call("calendar", self.base(), "七日签到")
        data = inner.get("data") if isinstance(inner.get("data"), dict) else {}
        current = data.get("current") if isinstance(data.get("current"), dict) else {}
        if current.get("signYn"):
            print("七日签到：已完成")
            return
        beans = self.award_beans(current.get("awardList"))
        signed = self.call("sign", self.base(), "七日签到")
        if str(signed.get("code") or "") != "0000":
            print(f"七日签到：{signed.get('message') or signed.get('code')}")
            return
        self.note("七日签到", beans)

    def tasks(self) -> Dict[str, Any]:
        inner = self.call("viewTask", self.base(), "每日任务")
        data = inner.get("data")
        return data if isinstance(data, dict) else {}

    def claim_task(self, task: Dict[str, Any]) -> None:
        name = str(task.get("name") or "任务")
        inner = self.signed(
            "missionGetAward",
            {
                **self.base(),
                "missionId": task.get("missionId"),
                "parameters": self.parameters("137280"),
            },
            name,
        )
        code = str(inner.get("code") or "")
        if code == "0000":
            self._prop_dirty = True
            self.note(name, self.award_beans(task.get("awardList")))
            return
        print(f"{name}：{inner.get('message') or code}")

    def claim_level(self, level: int, award_name: str) -> None:
        inner = self.signed(
            "awardReceive",
            {
                **self.base(),
                "type": 4,
                "level": level,
                "parameters": self.parameters("137284"),
            },
            f"活跃度{level}",
        )
        if str(inner.get("code") or "") != "0000":
            print(f"活跃度{level}：{inner.get('message') or inner.get('code')}")
            return
        self._prop_dirty = True
        self.note(f"活跃度{level}", bean_count(award_name))

    def settle_tasks(self, data: Dict[str, Any]) -> None:
        current = float_int(data.get("current"))
        for row in data.get("activationList") or []:
            if not isinstance(row, dict) or row.get("takeYn"):
                continue
            level = float_int(row.get("level"))
            if current >= level:
                self.claim_level(level, str(row.get("awardName") or ""))
        for task in data.get("taskList") or []:
            if not isinstance(task, dict):
                continue
            name = str(task.get("name") or "")
            state = float_int(task.get("state"), -1)
            if "银行卡" in name or "浏览" in name or "readTime=" in str(task.get("link") or ""):
                continue
            if state == 1:
                self.claim_task(task)

    def game_call(self, source: str) -> Dict[str, Any]:
        try:
            value = self.bridge().eval_js(source)
        except H5stError as exc:
            return {"ok": False, "reason": str(exc)}
        return value if isinstance(value, dict) else {"ok": False, "reason": "页面没有返回"}

    def enable_auto(self) -> Dict[str, Any]:
        return self.game_call(GAME_AUTO)

    def remember_props(self, rows: Any) -> None:
        if not isinstance(rows, list):
            return
        stock: Dict[int, int] = {}
        for row in rows:
            if not isinstance(row, dict) or row.get("propsType") is None:
                continue
            stock[float_int(row.get("propsType"))] = float_int(row.get("propsNum"))
        if stock:
            self._prop_stock = stock

    def props_use(self, kind: int) -> Dict[str, Any]:
        inner = self.call(
            "propsUse",
            {"clientType": "jdjr", "clientVersion": FINANCE_VERSION, "propsType": kind},
            "使用道具",
        )
        data = inner.get("data") if isinstance(inner.get("data"), dict) else {}
        self.remember_props(data.get("lastProps"))
        return {
            "ok": str(inner.get("code") or "") == "0000",
            "message": str(inner.get("message") or inner.get("code") or ""),
        }

    def endurance_once(self) -> str:
        if self._endurance_left is not None and self._endurance_left <= 0:
            return "stop"
        inner = self.call(
            "queryEnduranceMission",
            {**self.base(), "versionFlag": True},
            "补充能量",
        )
        data = inner.get("data") if isinstance(inner.get("data"), dict) else {}
        before = float_int(data.get("dailyEnduranceTimes"))
        self._endurance_left = before
        if before <= 0:
            print("补充能量：已完成")
            return "stop"
        mission = data.get("bizMissionInfoVO") if isinstance(data.get("bizMissionInfoVO"), dict) else {}
        juid = link_query(str(mission.get("targetUrl") or "")).get("juid") or ""
        if not juid:
            print("补充能量：没有任务")
            return "stop"
        signed = self.aar({"juid": juid, "PIN": self.pin})
        jumped = self.send(
            GW + "/gw2/generic/mission/h5/m/getJumpInfo",
            {
                "juid": juid,
                "signature": signed["signature"],
                "nonce": signed["nonce"],
                "jrAppVersion": FINANCE_VERSION,
                "systemEnv": "IOS" if self.os_name == "ios" else "ANDROID",
            },
            "补充能量",
            "GET",
        )
        unwrap_login(jumped, "补充能量")
        pause(3)
        after = self.call("queryEnduranceChance", self.base(), "补充能量")
        left = float_int((after.get("data") or {}).get("dailyEnduranceTimes"), before)
        self._endurance_left = left
        if left >= before:
            return "retry"
        self.grant_energy(REFILL_ENERGY)
        print(f"补充能量：已完成，还剩 {left} 次")
        return "ok"

    def endurance_times(self, count: int, title: str) -> None:
        done = 0
        for _ in range(count):
            if self._endurance_left is not None and self._endurance_left <= 0:
                break
            status = "retry"
            for attempt in range(3):
                status = self.endurance_once()
                if status != "retry":
                    break
                if attempt < 2:
                    print("补充能量：次数没有减少，准备重试")
                    continue
                print("补充能量：次数没有减少")
            if status == "ok":
                done += 1
                continue
            break
        if done:
            print(f"{title}：完成 {done} 次")

    def endurance_left(self) -> int:
        inner = self.call("queryEnduranceChance", self.base(), "补充能量")
        data = inner.get("data") if isinstance(inner.get("data"), dict) else {}
        return float_int(data.get("dailyEnduranceTimes"))

    def invite_energy(self) -> bool:
        """补能量没有次数时，用邀请面板的 addFlag 把待提能量加到炮台上。"""
        if self.endurance_left() > 0:
            return False
        inner = self.call(
            "queryInviterHelpInfo",
            {**self.base(), "addFlag": True},
            "邀请能量",
        )
        data = inner.get("data") if isinstance(inner.get("data"), dict) else {}
        gained = float_int(data.get("enduranceDurability"))
        pending = float_int(data.get("todayLastDurability"))
        cumulative = float_int(data.get("todayCumulativeDurability"))
        repeated = self._invite_seen and pending <= 0 and cumulative <= self._invite_cumulative
        self._invite_seen = True
        self._invite_cumulative = cumulative
        if gained <= 0 or repeated:
            print("邀请能量：没有可领")
            return False
        self.grant_energy(gained)
        print(f"邀请能量：能量 x{gained}")
        return True

    def grant_energy(self, amount: float) -> None:
        """把领到的能量写进炮台。没写回去的话，页面还停在 0，下一轮会立刻当成打空。"""
        gained = float(amount)
        if gained <= 0:
            return
        source = (
            "(() => {"
            f"const add = {gained};"
            "const box = window.__jrbyPoints || (window.__jrbyPoints = {});"
            "let game = null;"
            "try { const mod = window.__require && window.__require('MyGlobal');"
            " game = mod && (mod.default || mod); } catch (err) {}"
            "const current = parseFloat(game ? game.endurance : box.energy);"
            "const base = !isNaN(current) && current > 0 ? current : 0;"
            "const next = Math.round((base + add) * 10) / 10;"
            "box.floorAcks = box.okAcks || 0;"
            "box.floor = next;"
            "box.energy = next;"
            "box.known = true;"
            "if (game) game.endurance = next;"
            "return { ok: true, energy: next };"
            "})()"
        )
        try:
            self.bridge().eval_js(source)
        except H5stError:
            pass

    def can_refill(self) -> bool:
        """任务进度满 200% 后不再做补能量。桌面进入和助力能量还要领。"""
        return self._consumed < CONSUME_FULL

    def consumed_energy(self, tasks: List[Dict[str, Any]]) -> int:
        amount = 0
        for task in tasks:
            if "消耗能量" in str(task.get("name") or ""):
                amount = max(amount, float_int(task.get("currentValue")))
        return amount

    def pull_game(self) -> Dict[str, Any]:
        return self.game_call(GAME_PULL)

    def take_points(self, state: Dict[str, Any]) -> None:
        pending = state.get("pending") if isinstance(state.get("pending"), list) else []
        gained = 0
        for item in pending:
            gained += float_int(item)
        if gained <= 0:
            return
        self.points += gained
        print(f"打鱼：积分 x{gained}")

    def energy_empty(self, state: Dict[str, Any]) -> Optional[bool]:
        """页面还没回能量时返回 None。已经打到 0 才算这池耗尽。"""
        if not state.get("known"):
            return None
        try:
            value = float(state.get("energy"))
        except (TypeError, ValueError):
            return None
        return value <= 0

    def note_energy(self, state: Dict[str, Any]) -> None:
        """能量和上次打印的不一样就打出来，包括第一次读到的数。"""
        if not state.get("known"):
            return
        try:
            number = float(state.get("energy"))
        except (TypeError, ValueError):
            return
        shown = round(number, 1)
        if self._shown_energy is not None and shown == self._shown_energy:
            return
        self._shown_energy = shown
        text = str(int(shown)) if shown == int(shown) else f"{shown:g}"
        print(f"打鱼：能量 {text}")

    def hold_fire(self, hold: bool) -> None:
        """补能量的时候停炮，避免把刚补上的能量提前打掉。"""
        flag = "true" if hold else "false"
        try:
            self.bridge().eval_js(
                "(() => { window.__jrbyHold = " + flag + "; return { ok: true }; })()"
            )
        except H5stError:
            pass

    def start_shooting(self) -> bool:
        deadline = time.time() + GAME_READY_SECONDS
        last = ""
        while time.time() < deadline:
            state = self.enable_auto()
            if state.get("ok"):
                print("打鱼：开始开炮")
                return True
            last = str(state.get("reason") or "炮台还没准备好")
            time.sleep(2)
        print(f"打鱼：{last}")
        return False

    def use_prop_if_due(self, last_used: float, told_empty: bool) -> tuple:
        """开炮过程中每隔 20 秒用一个还有库存的道具。数量为 0 不再请求。"""
        if time.time() - last_used < PROP_GAP_SECONDS:
            return last_used, told_empty
        if self._prop_dirty:
            self._prop_dead = set()
            self._prop_dirty = False
            told_empty = False
        order = [kind for kind in PROP_TYPES if kind not in self._prop_dead]
        if self._prop_stock is not None:
            order = [kind for kind in order if self._prop_stock.get(kind, 0) > 0]
        if not order:
            if not told_empty:
                print("使用道具：已经用完")
            return time.time(), True
        for kind in order:
            result = self.props_use(kind)
            if result.get("ok"):
                print("使用道具：已完成")
                return time.time(), False
            self._prop_dead.add(kind)
            if self._prop_stock is None or self._prop_stock.get(kind, 0) <= 0:
                continue
            print(f"使用道具：{result.get('message') or '没有用出去'}")
            return time.time(), told_empty
        if not told_empty:
            print("使用道具：已经用完")
        return time.time(), True

    def fish_until_empty(self) -> bool:
        """一直开炮，直到页面上的能量打到 0。任务进度停在 200% 也继续打。"""
        if not self.start_shooting():
            return False
        self.hold_fire(False)
        self._shot_limited = False
        self._shown_energy = None
        try:
            self.bridge().eval_js(
                "(() => { const box = window.__jrbyPoints; "
                "if (!box) return { ok: true }; "
                "if (String(box.lastError || '').indexOf('1008') >= 0) box.lastError = ''; "
                "box.roundAcks = box.okAcks || 0; "
                "return { ok: true }; })()"
            )
        except H5stError:
            pass
        started = time.time()
        last_used = started
        told_empty = False
        seen = None
        try:
            return self._fish_loop(started, last_used, told_empty, seen)
        finally:
            self.hold_fire(True)

    def waiting_link(self, error: str) -> bool:
        return error.startswith("长连接") or error == "页面被挡住了" or error == "还没进房间"

    def _fish_loop(self, started: float, last_used: float, told_empty: bool, seen: Optional[int]) -> bool:
        down_since = None
        bad_since = None
        while time.time() - started < POOL_LIMIT_SECONDS:
            state = self.pull_game()
            error = str(state.get("error") or "")
            if error != self._fire_error:
                self._fire_error = error
                if error:
                    print(f"打鱼：{error}")
            if self.waiting_link(error) or error.startswith("开炮失败 1004"):
                if self.waiting_link(error):
                    bad_since = None
                    if down_since is None:
                        down_since = time.time()
                    if time.time() - down_since >= LINK_WAIT_SECONDS:
                        if error == "还没进房间":
                            reason = "还没进房间"
                        elif error == "页面被挡住了":
                            reason = "页面被挡住了"
                        else:
                            reason = "长连接没连上"
                        print(f"打鱼：{reason}，这轮先停")
                        return False
                else:
                    if bad_since is None:
                        bad_since = time.time()
                    if time.time() - bad_since >= FIRE_PARAM_WAIT_SECONDS:
                        print("打鱼：开炮参数不对，这轮先停")
                        return False
                time.sleep(2)
                continue
            down_since = None
            bad_since = None
            self.note_energy(state)
            self.remember_props(state.get("props"))
            dropped = float_int(state.get("coinDrop"))
            if dropped:
                print(f"打鱼：游戏币 x{dropped}")
            purse = float_int(state.get("purse"))
            if purse:
                self._coins = purse
            for level in state.get("gunLog") or []:
                print(f"切换炮台：{level}档")
            broke = "1007" in error or "余额不足" in error
            if broke and state.get("needCoin"):
                if self._bottom_claimed:
                    print("打鱼：游戏币不足")
                    return False
                self._bottom_claimed = True
                before = self._coins
                granted = self.refill_coins()
                time.sleep(1)
                latest = self.pull_game()
                after = float_int(latest.get("purse"))
                for level in latest.get("gunLog") or []:
                    print(f"切换炮台：{level}档")
                if after > before:
                    print(f"领取游戏币：x{after - before}")
                    self._coins = after
                    self._bottom_claimed = False
                    self.clear_fire_error()
                    continue
                if not granted and self._coin_fail:
                    print(f"领取游戏币：{self._coin_fail}")
                print("打鱼：游戏币不足")
                return False
            if not broke:
                self._bottom_claimed = False
            self.take_points(state)
            data = self.tasks()
            tasks = [row for row in data.get("taskList") or [] if isinstance(row, dict)]
            self.settle_tasks(data)
            last_used, told_empty = self.use_prop_if_due(last_used, told_empty)
            used = self.consumed_energy(tasks)
            self._consumed = used
            if "1008" in error or "今日开炮次数已达上限" in error:
                self._shot_limited = True
            if seen is None:
                seen = used
            elif used != seen:
                print(f"打鱼：累计消耗 {used}%")
                seen = used
            empty = self.energy_empty(state)
            # 上一轮留下的 0 还没被这轮开炮回包替换时，先不要当成打空。
            if empty and not state.get("fresh") and time.time() - started < 12:
                empty = False
            if self._shot_limited:
                print(f"打鱼：今日开炮已满，累计消耗 {used}%")
                return True
            if empty:
                print(f"打鱼：能量已耗尽，累计消耗 {used}%")
                return True
            self.enable_auto()
            time.sleep(FISH_POLL_SECONDS)
        print(f"打鱼：本轮开炮时间到了，累计消耗 {seen or 0}%")
        return False

    def run(self) -> None:
        try:
            self.help_author()
            self.call("loading", {**self.base(), "station": 1, "channel": "table", "parameters": self.parameters("137268")}, "进入捕鱼")
            self.sign_week()
            data = self.tasks()
            self.settle_tasks(data)
            if self.fish_until_empty():
                self.desktop_energy()
                if self.can_refill():
                    self.endurance_times(3, "第一次耗尽后补能量")
                    # 上一轮的 1008 只停那一轮。补完能量后清掉错误再开炮。
                    if self.fish_until_empty() and self._endurance_left != 0 and self.can_refill():
                        self.endurance_times(2, "再次耗尽后补能量")
                        self.fish_until_empty()
                    elif not self.can_refill():
                        print("补充能量：累计消耗已满，跳过")
                else:
                    print("补充能量：累计消耗已满，跳过")
                    self.fish_until_empty()
                while self.invite_energy() and self.fish_until_empty():
                    pass
            self.settle_tasks(self.tasks())
            print(f"账号收益：京豆🥔 x{self.beans}，积分 x{self.points}")
        finally:
            keep_extra("points", self.points)
            save_script_earnings(self.cookie, self.beans)
            self.close()
