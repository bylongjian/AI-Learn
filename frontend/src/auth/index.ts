/**
 * 鉴权 store 的 React 绑定。
 * useSyncExternalStore 让组件订阅同一份登录快照，避免每个页面各存一份状态。
 */

import { useSyncExternalStore } from 'react'
import { authStore } from '../services/client'
export { authStore }
// 服务端渲染快照也传 getSnapshot，保证首次渲染与客户端一致。
export function useAuthStore() {
  return useSyncExternalStore(authStore.subscribe, authStore.getSnapshot, authStore.getSnapshot)
}
