/**
 * Taro 应用入口。
 * 小程序/H5 启动时初始化登录态；页面本身由 Taro 路由渲染。
 */

import { PropsWithChildren } from 'react'
import { useLaunch } from '@tarojs/taro'
import { authStore } from './services/client'

import './app.css'

if (process.env.TARO_ENV === 'h5') {
  require('./styles/h5-reset.css')
}

function App({ children }: PropsWithChildren<any>) {
  // 启动时恢复本地登录态；失败也不阻塞，游客模式仍然可用。
  useLaunch(() => { void authStore.initialize() })
  // children 是将要会渲染的页面
  return children
}



export default App
