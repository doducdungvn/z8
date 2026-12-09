/**
 * zLo - Zalo Web Bridge Server (Node.js + zca-js)
 * - Đăng nhập Zalo Web bằng mã QR (lưu phiên tự động vào zalo_session.json)
 * - Nhận tin nhắn Zalo realtime và đẩy sang Backend Python (POST /api/zalo/incoming)
 * - Gửi tin nhắn tới Cá nhân (ThreadType.User = 0) hoặc Nhóm (ThreadType.Group = 1)
 */

const http = require("http");
const fs = require("fs");
const os = require("os");
const path = require("path");
const { Zalo, LoginQRCallbackEventType, ThreadType } = require("zca-js");

const BRIDGE_PORT = parseInt(process.env.ZALO_BRIDGE_PORT || "5007", 10);
const BACKEND_URL = (process.env.ZLO_BACKEND_URL || "http://127.0.0.1:5005").replace(/\/+$/, "");
const SESSION_PATH = path.join(__dirname, "zalo_session.json");

let currentApi = null;
let listenerStarted = false;
let loginInProgress = false;

const peerNameCache = new Map();
const recentBotMsgIds = new Map();
const recentBotPending = [];

function markBotSendingBoth(origThreadId, targetThreadId, text, isMedia = false) {
  markBotSending(targetThreadId, text, isMedia);
  if (origThreadId && String(origThreadId) !== String(targetThreadId)) {
    markBotSending(origThreadId, text, isMedia);
  }
}

function resolveTargetThreadId(threadId, tType) {
  if (tType === ThreadType.User && state.self_uid && threadId === state.self_uid && state.send2me_id) {
    return state.send2me_id;
  }
  return threadId;
}

function formatZaloError(err, defaultStage = "send") {
  const code = err?.code != null ? ` code=${err.code}` : "";
  const stack = String(err?.stack || "");
  let stage = defaultStage;
  if (stack.includes("uploadAttachment")) {
    stage = "uploadAttachment";
  } else if (stack.includes("sendMessage")) {
    stage = "sendMessage";
  }
  return `[${stage}${code}] ${err?.message || String(err)}`;
}

function pruneBotEchoCaches() {
  const now = Date.now();
  for (const [mid, ts] of recentBotMsgIds.entries()) {
    if (now - ts > 60_000) recentBotMsgIds.delete(mid);
  }
  while (recentBotPending.length > 0 && now - recentBotPending[0].ts > 15_000) {
    recentBotPending.shift();
  }
}

function markBotSending(threadId, text, isMedia = false) {
  pruneBotEchoCaches();
  recentBotPending.push({
    threadId: String(threadId || ""),
    text: String(text || "").trim(),
    isMedia: Boolean(isMedia),
    ts: Date.now()
  });
}

function markBotSentResult(result) {
  pruneBotEchoCaches();
  const now = Date.now();
  if (result?.message?.msgId != null) {
    recentBotMsgIds.set(String(result.message.msgId), now);
  }
  if (Array.isArray(result?.attachment)) {
    for (const att of result.attachment) {
      if (att?.msgId != null) {
        recentBotMsgIds.set(String(att.msgId), now);
      }
    }
  }
}

function isBotEcho(threadId, msgId, text, isMedia) {
  pruneBotEchoCaches();
  const sid = String(msgId || "");
  if (sid && recentBotMsgIds.has(sid)) {
    return true;
  }
  const tid = String(threadId || "");
  const cleanTxt = String(text || "").trim();
  for (let i = 0; i < recentBotPending.length; i++) {
    const entry = recentBotPending[i];
    if (entry.threadId !== tid) continue;
    if ((isMedia && entry.isMedia) || (entry.text && cleanTxt && entry.text === cleanTxt)) {
      recentBotPending.splice(i, 1);
      return true;
    }
  }
  return false;
}

function extractZaloMessageText(data) {
  if (!data) return { text: "", isMedia: false };
  const content = data.content;
  if (typeof content === "string") {
    return { text: content.trim(), isMedia: false };
  }
  if (content && typeof content === "object") {
    let text = String(content.title || content.description || "").trim();
    if (!text) {
      const mt = String(data.msgType || "").toLowerCase();
      if (mt.includes("photo") || mt.includes("image")) text = "[Ảnh Zalo]";
      else if (mt.includes("sticker")) text = "[Sticker Zalo]";
      else if (mt.includes("voice")) text = "[Tin nhắn thoại Zalo]";
      else if (mt.includes("video")) text = "[Video Zalo]";
      else text = "[Tệp/Ảnh Zalo]";
    }
    return { text, isMedia: true };
  }
  return { text: "", isMedia: false };
}

async function fetchBatchedGroupInfo(api, groupIds, maxGroups = 250, batchSize = 50) {
  const infoMap = {};
  const targetIds = groupIds.slice(0, maxGroups);
  if (typeof api.getGroupInfo !== "function") return infoMap;
  for (let i = 0; i < targetIds.length; i += batchSize) {
    const batch = targetIds.slice(i, i + batchSize);
    try {
      const infoRes = await api.getGroupInfo(batch);
      Object.assign(infoMap, infoRes?.gridInfoMap || {});
    } catch (_) {}
  }
  return infoMap;
}

async function refreshPeerNameCache(api) {
  try {
    if (typeof api.getAllFriends === "function") {
      const fList = await api.getAllFriends();
      if (Array.isArray(fList)) {
        for (const f of fList) {
          const uid = String(f.userId || f.uid || f.id || "");
          const nm = f.displayName || f.zaloName || f.username || "";
          if (uid && nm) peerNameCache.set("u:" + uid, nm);
        }
      }
    }
  } catch (_) {}
  try {
    if (typeof api.getAllGroups === "function") {
      const gRes = await api.getAllGroups();
      const gridMap = gRes?.gridVerMap || gRes || {};
      const groupIds = Object.keys(gridMap).filter((k) => /^\d+$/.test(k));
      if (groupIds.length > 0) {
        const infoMap = await fetchBatchedGroupInfo(api, groupIds, 250, 50);
        for (const gid of groupIds.slice(0, 250)) {
          const nm = infoMap[gid]?.name || "";
          if (nm) peerNameCache.set("g:" + gid, nm);
        }
      }
    }
  } catch (_) {}
}

const state = {
  connected: false,
  status: "disconnected", // disconnected | waiting_scan | scanned | connected | expired | declined | error
  self_uid: "",
  self_name: "",
  send2me_id: "",
  scanned_name: "",
  qr_base64: "",
  error: "",
  listener_active: false,
  updated_at: new Date().toISOString()
};

function touchState(patch) {
  Object.assign(state, patch, { updated_at: new Date().toISOString() });
}

function saveSession(creds) {
  try {
    const tmp = SESSION_PATH + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify(creds, null, 2), "utf8");
    fs.renameSync(tmp, SESSION_PATH);
  } catch (e) {
    console.error("[ZaloBridge] Lỗi lưu session:", e.message);
  }
}

function loadSession() {
  try {
    if (fs.existsSync(SESSION_PATH)) {
      return JSON.parse(fs.readFileSync(SESSION_PATH, "utf8"));
    }
  } catch (e) {
    console.error("[ZaloBridge] Lỗi đọc session file:", e.message);
  }
  return null;
}

function clearSession() {
  try {
    if (fs.existsSync(SESSION_PATH)) fs.unlinkSync(SESSION_PATH);
  } catch (_) {}
}

function postJsonToBackend(endpoint, payload) {
  return new Promise((resolve) => {
    try {
      const urlObj = new URL(BACKEND_URL + endpoint);
      const bodyStr = JSON.stringify(payload);
      const req = http.request(
        {
          hostname: urlObj.hostname,
          port: urlObj.port || 80,
          path: urlObj.pathname + urlObj.search,
          method: "POST",
          headers: {
            "Content-Type": "application/json; charset=utf-8",
            "Content-Length": Buffer.byteLength(bodyStr)
          },
          timeout: 8000
        },
        (res) => {
          let buf = "";
          res.on("data", (d) => (buf += d));
          res.on("end", () => resolve({ ok: res.statusCode >= 200 && res.statusCode < 300, status: res.statusCode, body: buf }));
        }
      );
      req.on("error", (err) => resolve({ ok: false, error: err.message }));
      req.on("timeout", () => {
        req.destroy();
        resolve({ ok: false, error: "timeout" });
      });
      req.write(bodyStr);
      req.end();
    } catch (e) {
      resolve({ ok: false, error: e.message });
    }
  });
}

async function attachApiAndStartListener(api) {
  currentApi = api;
  let selfUid = "";
  let selfName = "Tài khoản Zalo";
  let send2meId = "";

  try {
    if (typeof api.getOwnId === "function") {
      selfUid = String(api.getOwnId() || "");
    }
    if (typeof api.getContext === "function") {
      send2meId = String(api.getContext()?.loginInfo?.send2me_id || "");
    }
    if (typeof api.fetchAccountInfo === "function") {
      const info = await api.fetchAccountInfo();
      const prof = info?.profile || info || {};
      if (prof.displayName || prof.zaloName) selfName = prof.displayName || prof.zaloName;
      if (!selfUid && (prof.userId || prof.uid)) selfUid = String(prof.userId || prof.uid);
    }
  } catch (e) {
    console.warn("[ZaloBridge] Không lấy được chi tiết profile:", e.message);
  }

  touchState({
    connected: true,
    status: "connected",
    self_uid: selfUid,
    self_name: selfName,
    send2me_id: send2meId,
    qr_base64: "",
    error: ""
  });

  refreshPeerNameCache(api).catch(() => {});

  if (api.listener && !listenerStarted) {
    listenerStarted = true;
    api.listener.on("message", async (msg) => {
      try {
        if (!msg || !msg.data) return;

        const { text, isMedia } = extractZaloMessageText(msg.data);
        if (!text) return;

        const isGroup = msg.type === ThreadType.Group || msg.type === 1;
        const threadId = String(msg.threadId || (msg.isSelf ? msg.data.idTo : msg.data.uidFrom) || "");
        if (!threadId) return;

        const msgId = String(msg.data.msgId || Date.now());
        const replyText = msg.data.quote?.msg ? String(msg.data.quote.msg) : "";
        const peerName = peerNameCache.get((isGroup ? "g:" : "u:") + threadId) || "";

        if (msg.isSelf) {
          if (isBotEcho(threadId, msgId, text, isMedia)) return;
          await postJsonToBackend("/api/zalo/incoming", {
            channel: "zalo",
            is_self: true,
            is_media: isMedia,
            thread_id: threadId,
            thread_type: isGroup ? "group" : "user",
            sender_uid: state.self_uid || String(msg.data.uidFrom || ""),
            sender_name: state.self_name || "Bạn",
            peer_name: peerName,
            message_id: msgId,
            text,
            reply_text: replyText,
            timestamp: Date.now()
          });
          return;
        }

        const senderUid = String(msg.data.uidFrom || threadId);
        const senderName = String(msg.data.dName || senderUid);

        await postJsonToBackend("/api/zalo/incoming", {
          channel: "zalo",
          is_self: false,
          is_media: isMedia,
          thread_id: threadId,
          thread_type: isGroup ? "group" : "user",
          sender_uid: senderUid,
          sender_name: senderName,
          peer_name: peerName,
          message_id: msgId,
          text,
          reply_text: replyText,
          timestamp: Date.now()
        });
      } catch (err) {
        console.error("[ZaloBridge] Lỗi chuyển tiếp tin nhắn Zalo:", err.message);
      }
    });

    api.listener.on("closed", () => {
      listenerStarted = false;
      touchState({ listener_active: false });
      console.warn("[ZaloBridge] Zalo Web listener đã đóng kết nối.");
    });

    api.listener.on("error", (err) => {
      console.error("[ZaloBridge] Listener error:", err?.message || err);
    });

    try {
      api.listener.start();
      touchState({ listener_active: true });
      console.log(`[ZaloBridge] ✅ Đã bật Zalo Web listener (${selfName} | ${selfUid})`);
    } catch (e) {
      listenerStarted = false;
      touchState({ listener_active: false, error: "Không bật được listener: " + e.message });
    }
  }
}

function parseImageSizeFromBuffer(buf) {
  // PNG: 8-byte signature + 4-byte IHDR len + "IHDR" + 4-byte width + 4-byte height
  if (buf && buf.length >= 24 && buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4E && buf[3] === 0x47) {
    return { width: buf.readUInt32BE(16), height: buf.readUInt32BE(20) };
  }
  // JPEG: SOI (0xFF 0xD8), scan markers for SOF0..SOF15 (excluding DHT 0xC4, JPG 0xC8, DAC 0xCC)
  if (buf && buf.length >= 4 && buf[0] === 0xFF && buf[1] === 0xD8) {
    let pos = 2;
    while (pos + 1 < buf.length) {
      if (buf[pos] !== 0xFF) {
        pos++;
        continue;
      }
      while (pos < buf.length && buf[pos] === 0xFF) {
        pos++;
      }
      if (pos >= buf.length) break;
      const marker = buf[pos];
      if (marker === 0x00) {
        pos++;
        continue;
      }
      if (marker === 0x01 || (marker >= 0xD0 && marker <= 0xD9)) {
        pos++;
        continue;
      }
      if (pos + 2 >= buf.length) break;
      const segLen = buf.readUInt16BE(pos + 1);
      if (segLen < 2) break;
      const isSof =
        (marker >= 0xC0 && marker <= 0xC3) ||
        (marker >= 0xC5 && marker <= 0xC7) ||
        (marker >= 0xC9 && marker <= 0xCB) ||
        (marker >= 0xCD && marker <= 0xCF);
      if (isSof && pos + 7 < buf.length) {
        return { width: buf.readUInt16BE(pos + 6), height: buf.readUInt16BE(pos + 4) };
      }
      pos += 1 + segLen;
    }
  }
  return { width: 1036, height: 530 };
}

async function imageMetadataGetter(filePath) {
  const buf = fs.readFileSync(filePath);
  const { width, height } = parseImageSizeFromBuffer(buf);
  return { width, height, size: buf.length };
}

async function startQrLogin() {
  if (loginInProgress) {
    return { success: true, message: "Đang chờ quét mã QR...", state };
  }
  loginInProgress = true;
  stopCurrentApi();
  touchState({
    connected: false,
    status: "waiting_scan",
    qr_base64: "",
    scanned_name: "",
    error: ""
  });

  const zalo = new Zalo({ selfListen: true, checkUpdate: false, logging: false, imageMetadataGetter });

  zalo
    .loginQR({}, (event) => {
      try {
        if (!event) return;
        if (event.type === LoginQRCallbackEventType.QRCodeGenerated) {
          const img = event.data?.image || "";
          const dataUri = img.startsWith("data:") ? img : img ? `data:image/png;base64,${img}` : "";
          touchState({ status: "waiting_scan", qr_base64: dataUri, error: "" });
          console.log("[ZaloBridge] Đã tạo mã QR Zalo Web — chờ người dùng quét...");
        } else if (event.type === LoginQRCallbackEventType.QRCodeScanned) {
          touchState({
            status: "scanned",
            scanned_name: event.data?.display_name || "Người dùng Zalo",
            error: ""
          });
          console.log("[ZaloBridge] Đã quét QR, chờ xác nhận trên điện thoại...");
        } else if (event.type === LoginQRCallbackEventType.QRCodeExpired) {
          touchState({ status: "expired", qr_base64: "", error: "Mã QR đã hết hạn, vui lòng tạo mã mới." });
        } else if (event.type === LoginQRCallbackEventType.QRCodeDeclined) {
          touchState({ status: "declined", qr_base64: "", error: "Bạn đã từ chối đăng nhập trên điện thoại." });
        } else if (event.type === LoginQRCallbackEventType.GotLoginInfo) {
          if (event.data) {
            saveSession(event.data);
            console.log("[ZaloBridge] Đã lưu phiên đăng nhập Zalo Web (zalo_session.json).");
          }
        }
      } catch (cbErr) {
        console.error("[ZaloBridge] QR callback error:", cbErr.message);
      }
    })
    .then(async (api) => {
      loginInProgress = false;
      await attachApiAndStartListener(api);
    })
    .catch((err) => {
      loginInProgress = false;
      touchState({
        connected: false,
        status: "error",
        qr_base64: "",
        error: err?.message || String(err)
      });
      console.error("[ZaloBridge] Đăng nhập QR thất bại:", err?.message || err);
    });

  return { success: true, message: "Đang khởi tạo mã QR Zalo Web...", state };
}

async function reconnectFromSavedSession() {
  const creds = loadSession();
  if (!creds || !creds.cookie || !creds.imei) {
    return { success: false, error: "Chưa có phiên Zalo Web đã lưu. Hãy đăng nhập bằng mã QR." };
  }
  stopCurrentApi();
  try {
    const zalo = new Zalo({ selfListen: true, checkUpdate: false, logging: false, imageMetadataGetter });
    const api = await zalo.login(creds);
    await attachApiAndStartListener(api);
    return { success: true, message: "Đã tự động kết nối lại Zalo Web thành công!", state };
  } catch (err) {
    touchState({
      connected: false,
      status: "disconnected",
      error: "Phiên Zalo Web cũ đã hết hạn: " + (err?.message || err)
    });
    return { success: false, error: state.error };
  }
}

function stopCurrentApi() {
  try {
    if (currentApi && currentApi.listener && typeof currentApi.listener.stop === "function") {
      currentApi.listener.stop();
    }
  } catch (_) {}
  currentApi = null;
  listenerStarted = false;
  touchState({ connected: false, listener_active: false });
}

function readJsonBody(req) {
  return new Promise((resolve) => {
    const chunks = [];
    req.on("data", (chunk) => chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk)));
    req.on("end", () => {
      try {
        const body = Buffer.concat(chunks).toString("utf8");
        resolve(body ? JSON.parse(body) : {});
      } catch (_) {
        resolve({});
      }
    });
  });
}

function sendJson(res, statusCode, obj) {
  const data = JSON.stringify(obj);
  res.writeHead(statusCode, {
    "Content-Type": "application/json; charset=utf-8",
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type"
  });
  res.end(data);
}

const server = http.createServer(async (req, res) => {
  if (req.method === "OPTIONS") {
    res.writeHead(204, {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type"
    });
    return res.end();
  }

  const urlPath = (req.url || "").split("?")[0];

  if (req.method === "GET" && urlPath === "/zalo/status") {
    return sendJson(res, 200, { success: true, ...state, has_saved_session: fs.existsSync(SESSION_PATH) });
  }

  if (req.method === "POST" && urlPath === "/zalo/login_qr") {
    const out = await startQrLogin();
    return sendJson(res, 200, out);
  }

  if (req.method === "POST" && urlPath === "/zalo/reconnect") {
    const out = await reconnectFromSavedSession();
    return sendJson(res, out.success ? 200 : 400, out);
  }

  if (req.method === "POST" && urlPath === "/zalo/logout") {
    stopCurrentApi();
    clearSession();
    touchState({
      connected: false,
      status: "disconnected",
      self_uid: "",
      self_name: "",
      send2me_id: "",
      qr_base64: "",
      error: ""
    });
    return sendJson(res, 200, { success: true, message: "Đã đăng xuất Zalo Web." });
  }

  if (req.method === "POST" && urlPath === "/zalo/send") {
    const body = await readJsonBody(req);
    const threadId = String(body.thread_id || "").trim();
    const text = String(body.text || "").trim();
    const tType = String(body.thread_type || "user").toLowerCase() === "group" ? ThreadType.Group : ThreadType.User;

    if (!currentApi || !state.connected) {
      return sendJson(res, 400, { success: false, error: "Zalo Web chưa đăng nhập." });
    }
    if (!threadId || !text) {
      return sendJson(res, 400, { success: false, error: "Thiếu thread_id hoặc nội dung tin nhắn." });
    }
    const targetThreadId = resolveTargetThreadId(threadId, tType);
    try {
      markBotSendingBoth(threadId, targetThreadId, text, false);
      const result = await currentApi.sendMessage({ msg: text }, targetThreadId, tType);
      markBotSentResult(result);
      return sendJson(res, 200, { success: true, result });
    } catch (err) {
      return sendJson(res, 500, { success: false, error: formatZaloError(err, "sendMessage") });
    }
  }

  if (req.method === "POST" && urlPath === "/zalo/send_image") {
    const body = await readJsonBody(req);
    const threadId = String(body.thread_id || "").trim();
    const caption = String(body.caption || "").trim();
    const imageB64 = String(body.image_base64 || "").trim();
    const safeName = String(body.filename || "kqxs.png").replace(/[^a-zA-Z0-9._-]/g, "_") || "kqxs.png";
    const jpegB64 = String(body.jpeg_base64 || "").trim();
    const jpegSafeName = String(body.jpeg_filename || "").replace(/[^a-zA-Z0-9._-]/g, "_");
    const tType = String(body.thread_type || "user").toLowerCase() === "group" ? ThreadType.Group : ThreadType.User;

    if (!currentApi || !state.connected) {
      return sendJson(res, 400, { success: false, error: "Zalo Web chưa đăng nhập." });
    }
    if (!threadId || !imageB64) {
      return sendJson(res, 400, { success: false, error: "Thiếu thread_id hoặc dữ liệu ảnh." });
    }

    const targetThreadId = resolveTargetThreadId(threadId, tType);
    const imgBuf = Buffer.from(imageB64, "base64");
    const isJpgPrimary = imgBuf.length >= 2 && imgBuf[0] === 0xFF && imgBuf[1] === 0xD8;
    const baseNoExt = safeName.replace(/\.[^.]+$/, "") || "kqxs";
    const primaryFilename = isJpgPrimary
      ? (safeName.toLowerCase().endsWith(".jpg") || safeName.toLowerCase().endsWith(".jpeg") ? safeName : `${baseNoExt}.jpg`)
      : (safeName.toLowerCase().endsWith(".png") ? safeName : `${baseNoExt}.png`);
    const { width, height } = parseImageSizeFromBuffer(imgBuf);
    const primaryAttachment = {
      data: imgBuf,
      filename: primaryFilename,
      metadata: {
        totalSize: imgBuf.length,
        width,
        height,
      },
    };

    let jpgBuf = null;
    let jpgAttachment = null;
    if (jpegB64) {
      jpgBuf = Buffer.from(jpegB64, "base64");
      const { width: jw, height: jh } = parseImageSizeFromBuffer(jpgBuf);
      const jName = jpegSafeName
        ? (jpegSafeName.toLowerCase().endsWith(".jpg") || jpegSafeName.toLowerCase().endsWith(".jpeg") ? jpegSafeName : `${jpegSafeName}.jpg`)
        : `${baseNoExt}.jpg`;
      jpgAttachment = {
        data: jpgBuf,
        filename: jName,
        metadata: {
          totalSize: jpgBuf.length,
          width: jw,
          height: jh,
        },
      };
    }

    markBotSendingBoth(threadId, targetThreadId, "", true);

    let imgResult = null;
    let usedStrategy = "";
    const attemptErrors = [];

    const attempts = [
      {
        name: "buffer_primary",
        run: async () => await currentApi.sendMessage({ msg: "", attachments: [primaryAttachment] }, targetThreadId, tType),
      },
    ];
    if (jpgAttachment) {
      attempts.push({
        name: "buffer_jpeg",
        run: async () => await currentApi.sendMessage({ msg: "", attachments: [jpgAttachment] }, targetThreadId, tType),
      });
    }
    attempts.push({
      name: "tempfile",
      run: async () => {
        const useBuf = jpgBuf || imgBuf;
        const ext = jpgBuf || isJpgPrimary ? ".jpg" : ".png";
        const tmpPath = path.join(os.tmpdir(), "zlo_" + Date.now() + "_" + Math.random().toString(36).slice(2, 8) + ext);
        fs.writeFileSync(tmpPath, useBuf);
        try {
          return await currentApi.sendMessage({ msg: "", attachments: [tmpPath] }, targetThreadId, tType);
        } finally {
          try {
            if (fs.existsSync(tmpPath)) fs.unlinkSync(tmpPath);
          } catch (_) {}
        }
      },
    });

    for (const att of attempts) {
      try {
        imgResult = await att.run();
        usedStrategy = att.name;
        break;
      } catch (err) {
        attemptErrors.push(`${att.name}: ${formatZaloError(err)}`);
      }
    }

    if (imgResult) {
      markBotSentResult(imgResult);
      if (caption) {
        try {
          markBotSendingBoth(threadId, targetThreadId, caption, false);
          const textResult = await currentApi.sendMessage({ msg: caption }, targetThreadId, tType);
          markBotSentResult(textResult);
        } catch (tErr) {
          return sendJson(res, 200, {
            success: true,
            image_sent: true,
            text_sent: false,
            strategy: usedStrategy,
            warning: "Đã gửi ảnh KQXS nhưng lỗi gửi phần chữ (" + formatZaloError(tErr, "sendText") + ")",
            result: imgResult,
          });
        }
      }
      return sendJson(res, 200, {
        success: true,
        image_sent: true,
        text_sent: Boolean(caption),
        strategy: usedStrategy,
        result: imgResult,
      });
    }

    const combinedErr = attemptErrors.join(" | ");
    console.error("[ZaloBridge] send_image failed:", threadId, "-> target:", targetThreadId, "type:", tType, combinedErr);

    if (caption) {
      try {
        markBotSendingBoth(threadId, targetThreadId, caption, false);
        const fbRes = await currentApi.sendMessage({ msg: caption }, targetThreadId, tType);
        markBotSentResult(fbRes);
        return sendJson(res, 200, {
          success: true,
          image_sent: false,
          text_sent: true,
          warning: "Đã gửi bản chữ KQXS nhưng Zalo từ chối gửi ảnh (" + combinedErr + ")",
          result: fbRes,
        });
      } catch (fbErr) {
        return sendJson(res, 500, {
          success: false,
          image_sent: false,
          text_sent: false,
          error: combinedErr + " | gửi chữ cũng lỗi: " + formatZaloError(fbErr, "sendText"),
        });
      }
    }

    return sendJson(res, 500, {
      success: false,
      image_sent: false,
      text_sent: false,
      error: combinedErr,
    });
  }

  if (req.method === "GET" && urlPath === "/zalo/contacts") {
    if (!currentApi || !state.connected) {
      return sendJson(res, 400, { success: false, error: "Zalo Web chưa đăng nhập.", friends: [], groups: [] });
    }
    const friends = [];
    const groups = [];
    try {
      if (typeof currentApi.getAllFriends === "function") {
        const fList = await currentApi.getAllFriends();
        if (Array.isArray(fList)) {
          for (const f of fList) {
            const uid = String(f.userId || f.uid || f.id || "");
            if (!uid) continue;
            const fname = f.displayName || f.zaloName || f.username || uid;
            if (fname && fname !== uid) peerNameCache.set("u:" + uid, fname);
            friends.push({
              id: `zalo:${uid}`,
              uid,
              name: fname,
              type: "user"
            });
          }
        }
      }
    } catch (e) {
      console.warn("[ZaloBridge] getAllFriends warn:", e.message);
    }

    try {
      if (typeof currentApi.getAllGroups === "function") {
        const gRes = await currentApi.getAllGroups();
        const gridMap = gRes?.gridVerMap || gRes || {};
        const groupIds = Object.keys(gridMap).filter((k) => /^\d+$/.test(k));
        if (groupIds.length > 0) {
          const infoMap = await fetchBatchedGroupInfo(currentApi, groupIds, 250, 50);
          for (const gid of groupIds.slice(0, 250)) {
            const gInfo = infoMap[gid] || {};
            const gname = gInfo.name || `Nhóm Zalo ${gid}`;
            if (gInfo.name) peerNameCache.set("g:" + gid, gInfo.name);
            groups.push({
              id: `zalog:${gid}`,
              uid: gid,
              name: gname,
              type: "group"
            });
          }
        }
      }
    } catch (e) {
      console.warn("[ZaloBridge] getAllGroups warn:", e.message);
    }

    const self = state.self_uid
      ? { id: `zalo:${state.self_uid}`, uid: state.self_uid, name: state.self_name || "Chính Zalo chạy bot", type: "self" }
      : null;
    return sendJson(res, 200, { success: true, self, friends, groups });
  }

  return sendJson(res, 404, { success: false, error: "Not found" });
});

server.listen(BRIDGE_PORT, "127.0.0.1", async () => {
  console.log(`[ZaloBridge] Listening on http://127.0.0.1:${BRIDGE_PORT} -> Backend: ${BACKEND_URL}`);
  if (fs.existsSync(SESSION_PATH)) {
    console.log("[ZaloBridge] Phát hiện phiên Zalo Web đã lưu -> Đang tự động kết nối lại...");
    await reconnectFromSavedSession();
  }
});
