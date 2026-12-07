const { BASE_URL } = require('../../utils/config');

Page({
  data: {
    tenant: 'default',
    username: '',
    password: '',
    loading: false,
    error: ''
  },

  onInput(e) {
    this.setData({ [e.currentTarget.dataset.field]: e.detail.value, error: '' });
  },

  submit() {
    const tenant = (this.data.tenant || 'default').trim();
    const username = this.data.username.trim();
    const password = this.data.password;
    if (!username || !password) {
      this.setData({ error: '请输入用户名和密码' });
      return;
    }
    this.setData({ loading: true, error: '' });
    wx.request({
      url: BASE_URL + '/api/auth/login',
      method: 'POST',
      header: { 'content-type': 'application/json' },
      data: { tenant_id: tenant, username, password },
      success: (res) => {
        if (res.statusCode >= 200 && res.statusCode < 300) {
          wx.setStorageSync('lo_access_token', res.data.access_token);
          wx.setStorageSync('lo_refresh_token', res.data.refresh_token);
          wx.setStorageSync('lo_tenant_id', res.data.tenant_id);
          wx.setStorageSync('lo_username', res.data.username);
          wx.reLaunch({ url: '/pages/todo/todo' });
        } else {
          this.setData({ error: (res.data && res.data.detail) || '用户名或密码错误' });
        }
      },
      fail: () => this.setData({ error: '无法连接服务器' }),
      complete: () => this.setData({ loading: false })
    });
  }
});
