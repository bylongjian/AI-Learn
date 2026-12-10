/**
 * 登录相关的类型与运行时校验。
 * 接口返回和本地缓存都可能是旧数据/被篡改的数据，isProfile 在使用前逐字段检查。
 */

// 后端 /user/profile 的返回结构；average_accuracy 为 null 表示还没有作答记录。
export interface UserProfile {
  id: string
  nickname: string
  avatar_url: string
  total_xp: number
  quiz_count: number
  correct_count: number
  average_accuracy: number | null
  is_test: boolean
}
export interface LoginResult { token: string; expires_in: number; user: UserProfile }
export interface Credentials { token: string; userId: string }

// 运行时类型守卫：id 必须是正整数，统计值必须是非负安全整数，
// 头像允许空串（未设置），但不接受任意类型。
export function isProfile(value: unknown): value is UserProfile {
  if (!value || typeof value !== 'object') return false
  const p = value as UserProfile
  return typeof p.id === 'string' && /^\d+$/.test(p.id) && p.id !== '0' &&
    typeof p.nickname === 'string' && !!p.nickname.trim() && typeof p.avatar_url === 'string' &&
    [p.total_xp, p.quiz_count, p.correct_count].every(n => Number.isSafeInteger(n) && n >= 0) &&
    (p.average_accuracy === null || (Number.isFinite(p.average_accuracy) && p.average_accuracy >= 0 && p.average_accuracy <= 100)) &&
    typeof p.is_test === 'boolean'
}
