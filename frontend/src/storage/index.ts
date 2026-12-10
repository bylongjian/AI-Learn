/**
 * 本机存储的 Taro 实现与 React 绑定。
 * key 设计：游客用固定 key，登录用户追加 :user:<id>，物理隔离不同账号。
 */

import Taro from '@tarojs/taro'
import { useSyncExternalStore } from 'react'
import { createLearningStore } from './store'
import { authStore } from '../services/client'

const STORAGE_KEY = 'xueximie-learning-v1'
// 登录状态变化时自动切换 scope；组件通过 useLearningStore 订阅快照。
export const learningStore = createLearningStore({
  read: scope => Taro.getStorageSync(scope === 'guest' ? STORAGE_KEY : `${STORAGE_KEY}:${scope}`),
  write: (value, scope) => Taro.setStorageSync(scope === 'guest' ? STORAGE_KEY : `${STORAGE_KEY}:${scope}`, value),
})
const activateIdentity = () => learningStore.activateScope(authStore.getSnapshot().user?.id || null)
authStore.subscribe(activateIdentity)
activateIdentity()
export function useLearningStore() {
  return useSyncExternalStore(learningStore.subscribe, learningStore.getSnapshot, learningStore.getSnapshot)
}
