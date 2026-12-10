/**
 * 平台客户端装配：把 Taro 的网络/存储能力注入到 store 与 API。
 * localDevLogin 只在 H5 且 API 指向本机时开启，避免线上暴露测试登录入口。
 */

import Taro from '@tarojs/taro'
import { createApi } from './api'
import { createAuthStore } from '../auth/store'
import { uploadDocumentFile } from './document-upload'

const AUTH_KEY = 'xueximie-auth-v1'
let activeAuth: ReturnType<typeof createAuthStore> | undefined
// API_BASE_URL / LOCAL_DEV_LOGIN 由 Taro defineConstants 注入（见 config/）。
export const api = createApi(options => Taro.request(options), API_BASE_URL, {
  credentials: () => activeAuth?.credentials() || null,
  onUnauthorized: token => activeAuth?.expire(token),
}, uploadDocumentFile)
export const localDevLogin = LOCAL_DEV_LOGIN && /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?\/?$/.test(API_BASE_URL)
// activeAuth 先赋值再提供给 api 的 credentials 回调，避免初始化顺序问题。
export const authStore = activeAuth = createAuthStore({
  read: () => Taro.getStorageSync(AUTH_KEY),
  write: value => Taro.setStorageSync(AUTH_KEY, value),
  clear: () => Taro.removeStorageSync(AUTH_KEY),
}, {
  platform: process.env.TARO_ENV || 'h5',
  devEnabled: localDevLogin,
  getCode: async () => (await Taro.login({ timeout: 10000 })).code,
  login: code => api.login(code).promise,
  devLogin: account => api.devLogin(account).promise,
  getProfile: () => api.getProfile().promise,
})
