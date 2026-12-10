/**
 * 会话读取/报告生成的单例装配。
 * 报告保存成功后刷新云端列表和用户 XP，让“我的”页面立即看到变化。
 */

import { api, authStore } from './client'
import { createSessionAccess } from './cloud-session'
import { learningStore } from '../storage'
import { historyStore } from '../history'

// 回调里的 refreshProfile(true) 会排队到当前 GET 之后，确保读到刚提交的 XP。
export const sessionAccess = createSessionAccess(learningStore, api, userId => {
  historyStore.invalidate(userId)
  void authStore.refreshProfile(true)
})
