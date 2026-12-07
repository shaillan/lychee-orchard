const { BASE_URL } = require('./utils/config');

App({
  onLaunch() {
    // 后端开了鉴权且本地没有 token 时，先进入登录页；默认演示模式直接进首页。
    wx.request({
      url: BASE_URL + '/api/auth/config',
      method: 'GET',
      success: (res) => {
        if (!res.data || !res.data.auth_enabled) return;
        if (!wx.getStorageSync('lo_access_token')) {
          wx.reLaunch({ url: '/pages/login/login' });
        }
      }
    });
  },
  globalData: {}
});
