/**
 * 学习范围守卫。
 * 登录续期失败或账号被切换时，主题草稿属于原账号，不能继续用新账号出题。
 */

/** Keep an account's draft private when renewal fails or switches the identity. */
// 只在“原本已登录”的情况下要求 scope 不变；游客登录成功后切到用户 scope 是允许的。
export async function prepareLearningScope(auth: { ensureSession(): Promise<void> }, store: { getScope(): string }): Promise<string> {
  const startingScope = store.getScope()
  await auth.ensureSession()
  const scope = store.getScope()
  if (startingScope !== 'guest' && scope !== startingScope) {
    throw new Error('登录已失效或账号已切换，学习主题仍保留在原账号。请重新登录后重试。')
  }
  return scope
}
