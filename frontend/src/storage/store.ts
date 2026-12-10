/**
 * 本机学习记录的 store。
 * 按账号分 scope 存储：游客用 guest，登录用户用 user:<id>，切换账号时互不覆盖。
 * 写入失败（隐私模式/配额满）时仍保留内存快照，并给出“关闭后可能丢失”的提示。
 */

import { emptyState, restoreState } from '../domain/learning.ts'
import type { SavedState, Session } from '../domain/types'

interface Driver { read(scope?: string): unknown; write(value: SavedState, scope?: string): void }
export interface Snapshot { saved: SavedState; storageFailed: boolean; notice: string }

// driver 抽象读写，H5/小程序/测试可以各自实现。
export function createLearningStore(driver: Driver) {
  let scope = 'guest'
  const snapshots = new Map<string, Snapshot>()
  let snapshot: Snapshot
  let recoveryNotice = ''
  function read(): Snapshot {
    try {
      const restored = restoreState(driver.read(scope))
      recoveryNotice = restored.warning
      return { saved: restored.state, storageFailed: false, notice: restored.warning }
    } catch {
      recoveryNotice = ''
      return { saved: emptyState(), storageFailed: true, notice: '暂时无法读取设备记录，本次仍可继续学习。' }
    }
  }
  snapshot = read()
  const listeners = new Set<() => void>()
  function save(saved: SavedState) {
    let storageFailed = false
    try { driver.write(saved, scope) } catch { storageFailed = true }
    snapshot = { saved, storageFailed, notice: storageFailed ? '本次记录仅在当前页面保留，关闭后可能丢失。' : recoveryNotice }
    listeners.forEach(listener => listener())
  }
  return {
    getScope: () => scope,
    // 切换账号前先把当前快照存入内存表；切回来时优先复用，避免重复读存储。
    activateScope(userId: string | null) {
      const nextScope = userId === null ? 'guest' : `user:${userId}`
      if (nextScope === scope) return
      snapshots.set(scope, snapshot); scope = nextScope
      snapshot = snapshots.get(scope) || read()
      recoveryNotice = snapshot.storageFailed ? '' : snapshot.notice
      listeners.forEach(listener => listener())
    },
    getSnapshot: () => snapshot,
    subscribe(listener: () => void) { listeners.add(listener); return () => { listeners.delete(listener) } },
    setDraft(draft: string) { save({ ...snapshot.saved, draft }) },
    // expectedScope 防止异步任务在账号切换后把结果写进新账号；
    // 已存在同一 quiz_id 就替换，否则插到列表最前面。
    saveSession(session: Session, expectedScope = scope) {
      if (expectedScope !== scope) return false
      const sessions = snapshot.saved.sessions
      const exists = sessions.some(s => s.quiz.quiz_id === session.quiz.quiz_id)
      save({ ...snapshot.saved, sessions: exists ? sessions.map(s => s.quiz.quiz_id === session.quiz.quiz_id ? session : s) : [session, ...sessions] })
      return true
    },
    findSession(id?: string) { return snapshot.saved.sessions.find(s => s.quiz.quiz_id === id) },
  }
}
