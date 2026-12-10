/**
 * 跨页面复用的基础组件与导航工具。
 * 图标、按钮、加载/失败/空状态都集中在这里，保证各页面视觉和交互一致。
 */

import type { ReactNode } from 'react'
import Taro from '@tarojs/taro'
import { Button, Image, Text, View } from '@tarojs/components'
import { iconAssets } from './icons'
import { learningStore } from '../storage'

export type IconName = 'home' | 'layers' | 'user' | 'left' | 'right' | 'arrow' | 'check' | 'success' | 'close' | 'search' | 'clock' | 'document' | 'book' | 'refresh' | 'alert' | 'plus' | 'spark'
// 图标按“名称-色调”从静态资源表里取；取不到时回落到 muted，避免图片裂开。
export function Icon({ name, tone = 'muted', className = '' }: { name: IconName; tone?: string; className?: string }) {
  return <Image className={`icon ${className}`} src={iconAssets[`${name}-${tone}`] || iconAssets[`${name}-muted`]} mode='scaleToFill' />
}
// 统一按钮封装：禁用时传 disabled 属性，label 用作无障碍名称。
export function Btn({ children, onClick, className = 'primary', disabled = false, label }: { children: ReactNode; onClick: () => void; className?: string; disabled?: boolean; label?: string }) {
  return <Button className={className} onClick={onClick} {...(disabled ? { disabled: true } : {})} hoverClass='button-pressed' hoverStartTime={0} hoverStayTime={60} ariaLabel={label}>{children}</Button>
}
// 报告页可能被连续点击：复用同一个导航 Promise，避免打开多个页面。
let reportNavigation: Promise<unknown> | undefined
export function goReport(quizId: string, from: 'index' | 'library' | 'profile') {
  if (reportNavigation) return reportNavigation
  // 原生提示不可用时，仍允许打开报告与重试。
  void Taro.showLoading({ title: '正在打开报告', mask: true }).catch(() => {})
  reportNavigation = (async () => {
    let failed = false
    try { await Taro.navigateTo({ url: `/pages/report/index?id=${encodeURIComponent(quizId)}&from=${from}` }) }
    catch { failed = true }
    await Promise.resolve().then(() => Taro.hideLoading({ noConflict: true })).catch(() => {})
    if (failed) await Taro.showToast({ title: '报告页面未打开，请重试', icon: 'none' }).catch(() => {})
  })().finally(() => { reportNavigation = undefined })
  return reportNavigation
}
let rootNavigation: Promise<unknown> | undefined
// 小程序主页面是 tab 页，必须 switchTab；H5 没有 tabBar，用 reLaunch 清栈。
export function goRoot(page: 'index' | 'library' | 'profile') {
  if (rootNavigation) return rootNavigation
  const url = `/pages/${page}/index`
  rootNavigation = (process.env.TARO_ENV === 'weapp' ? Taro.switchTab({ url }) : Taro.reLaunch({ url }))
    .catch(() => Taro.showToast({ title: '页面切换未完成，请重试', icon: 'none' }))
    .finally(() => { rootNavigation = undefined })
  return rootNavigation
}
// “再学一个主题”：清空草稿并回到首页。
export function newTopic() { learningStore.setDraft(''); return goRoot('index') }
// 空状态默认引导去闯关，调用方可以覆盖文案和动作。
export function Empty({ title, copy, action = '去闯关', onAction = newTopic, symbol = 'book' }: { title: string; copy: string; action?: string; onAction?: () => void; symbol?: IconName }) {
  return <View className='empty-state'><Icon name={symbol} tone='soft' /><View className='empty-title'>{title}</View><View className='empty-copy'>{copy}</View><Btn className='text-action' onClick={onAction}>{action} <Icon name='arrow' tone='brand' /></Btn></View>
}
// 加载态展示三个步骤；第三步始终显示为 pending，表达“还在进行”。
export function Loading({ report = false, onCancel, cancelLabel }: { report?: boolean; onCancel: () => void; cancelLabel?: string }) {
  const steps = report ? ['汇总本轮答题情况', '找出答对与待巩固的知识点', '生成知识总结与学习建议'] : ['理解学习主题', '梳理关键知识点', '准备题目、选项与知识讲解']
  return <View className='loading-state'><View className='loader-orbit'><Icon name={report ? 'document' : 'spark'} tone='brand' /></View><View className='state-title'>{report ? '整理这一轮的收获' : '把好奇，变成一小关'}</View><View className='state-copy'>{report ? '答题记录已保留，正在整理知识总结。' : '正在整理主题和题目，请稍等片刻。'}</View><View className='generation-steps'>{steps.map((step, index) => <View className={`generation-step${index === 2 ? ' pending' : ''}`} key={step}>{index === 2 ? <View className='mini-dot' /> : <Icon name='check' tone='green' />}<Text>{step}</Text></View>)}</View><Btn className='secondary-text' onClick={onCancel}>{cancelLabel || (report ? '返回我的' : '返回修改主题')}</Btn></View>
}
// 失败态保留已输入/已作答的内容，并给出重试与返回两个出口。
export function Failure({ report = false, readOnly = false, detail, error, onRetry, onCancel, cancelLabel, title, copy, retryLabel }: { report?: boolean; readOnly?: boolean; detail: string; error?: string; onRetry: () => void; onCancel: () => void; cancelLabel?: string; title?: string; copy?: string; retryLabel?: string }) {
  return <View className='failure-state'><Icon name='alert' tone='soft' /><View className='state-title'>{title || (readOnly ? '报告暂时无法读取' : report ? '报告暂时没有生成' : '这次没有生成成功')}</View><View className='state-copy'>{copy || (readOnly ? '可能是连接暂时中断了。\n已有的学习记录会保留，请重试。' : report ? '答题记录和成绩都已保留。\n可以重新整理，不需要再答一遍。' : '可能是连接暂时中断了。\n你的输入还在，稍后再试一次。')}</View><View className='failure-detail'>{detail}</View>{error && <View className='field-error'>{error}</View>}<Btn onClick={onRetry}>{retryLabel || (readOnly ? '重新读取' : '重新生成')}</Btn><Btn className='secondary-text' onClick={onCancel}>{cancelLabel || (report ? '返回我的' : '返回修改主题')}</Btn></View>
}
