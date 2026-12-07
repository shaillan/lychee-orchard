const { BASE_URL } = require('./config');

const ACCESS_KEY = 'lo_access_token';
const REFRESH_KEY = 'lo_refresh_token';
const TENANT_KEY = 'lo_tenant_id';

function authHeader() {
  const token = wx.getStorageSync(ACCESS_KEY);
  return token ? { Authorization: 'Bearer ' + token } : {};
}

function clearAuth() {
  wx.removeStorageSync(ACCESS_KEY);
  wx.removeStorageSync(REFRESH_KEY);
  wx.removeStorageSync(TENANT_KEY);
}

function redirectToLogin() {
  clearAuth();
  wx.reLaunch({ url: '/pages/login/login' });
}

function refreshToken() {
  return new Promise((resolve) => {
    const refresh = wx.getStorageSync(REFRESH_KEY);
    if (!refresh) { resolve(false); return; }
    wx.request({
      url: BASE_URL + '/api/auth/refresh',
      method: 'POST',
      header: { 'content-type': 'application/json' },
      data: {
        tenant_id: wx.getStorageSync(TENANT_KEY) || 'default',
        refresh_token: refresh
      },
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          wx.setStorageSync(ACCESS_KEY, res.data.access_token);
          wx.setStorageSync(REFRESH_KEY, res.data.refresh_token);
          wx.setStorageSync(TENANT_KEY, res.data.tenant_id);
          resolve(true);
        } else {
          resolve(false);
        }
      },
      fail() { resolve(false); }
    });
  });
}

function requestOnce(path, method, data) {
  return new Promise((resolve, reject) => {
    wx.request({
      url: BASE_URL + path,
      method: method || 'GET',
      data: data || {},
      header: Object.assign({ 'content-type': 'application/json' }, authHeader()),
      timeout: 10000,   // 默认 60s 会让「没反应」持续一分钟，超时就报错让页面重试
      success(res) {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(res.data);
        } else {
          const detail = res.data && res.data.detail;
          const error = new Error(typeof detail === 'string' ? detail : ('HTTP ' + res.statusCode));
          error.statusCode = res.statusCode;
          reject(error);
        }
      },
      fail(err) {
        reject(new Error((err && err.errMsg) || '网络请求失败，请检查后端是否启动'));
      }
    });
  });
}

async function request(path, method, data) {
  try {
    return await requestOnce(path, method, data);
  } catch (err) {
    if (err.statusCode !== 401 || /\/api\/auth\//.test(path)) throw err;
    const ok = await refreshToken();
    if (!ok) { redirectToLogin(); throw new Error('登录已过期，请重新登录'); }
    return requestOnce(path, method, data);
  }
}

function uploadOnce(path, filePath, formData) {
  return new Promise((resolve, reject) => {
    wx.uploadFile({
      url: BASE_URL + path,
      filePath,
      name: 'file',
      formData: formData || {},
      header: authHeader(),
      success(res) {
        let data = res.data;
        try { data = JSON.parse(data); } catch (e) { /* 保留原始文本 */ }
        if (res.statusCode >= 200 && res.statusCode < 300) {
          resolve(data);
        } else {
          const detail = data && data.detail;
          const error = new Error(typeof detail === 'string' ? detail : ('HTTP ' + res.statusCode));
          error.statusCode = res.statusCode;
          reject(error);
        }
      },
      fail(err) {
        reject(new Error((err && err.errMsg) || '图片上传失败'));
      }
    });
  });
}

async function upload(path, filePath, formData) {
  try {
    return await uploadOnce(path, filePath, formData);
  } catch (err) {
    if (err.statusCode !== 401) throw err;
    const ok = await refreshToken();
    if (!ok) { redirectToLogin(); throw new Error('登录已过期，请重新登录'); }
    return uploadOnce(path, filePath, formData);
  }
}

function imgUrl(p) {
  if (!p) return '';
  return /^https?:/i.test(p) ? p : BASE_URL + p;
}

module.exports = { request, upload, imgUrl, BASE_URL };
