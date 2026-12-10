/**
 * 报告列表与历史加载反馈。
 * 首页/我的只展示最近几条，“题库”页的完整列表由 library 页面自己渲染。
 */

import { Text, View } from '@tarojs/components'
import { Btn, goReport, Icon } from './common'
import type { HistoryRow } from '../history/store'
import type { HistorySnapshot } from '../history/store'

// 列表只显示日期，不显示具体时间，避免同一天多条记录显得杂乱。
export function historyTime(value: string) {
  const date = new Date(value)
  return `${date.getFullYear()}/${String(date.getMonth() + 1).padStart(2, '0')}/${String(date.getDate()).padStart(2, '0')}`
}
// from 决定进入报告页后的返回目标。
export function ReportRows({ rows, from }: { rows: HistoryRow[]; from: 'index' | 'profile' }) {
  return <View className='list-surface'>{rows.map(row => <Btn className='report-row' key={row.quiz_id} onClick={() => { void goReport(row.quiz_id, from) }}><View><View className='row-title'>{row.title}</View><View className='row-detail'>{row.correct_count} / {row.question_count} 题 · {row.accuracy}% · {historyTime(row.created_at)}{row.local && !row.local.report ? ' · 报告待同步' : ''}</View></View><Icon name='right' /></Btn>)}</View>
}
// 统一处理三种反馈：加载中、加载失败可重试、还有更多可翻页。
export function HistoryFeedback({ history }: { history: HistorySnapshot & { refresh(): void; loadMore(): void } }) {
  return <>
    {(history.loading || (!history.loaded && !history.error)) && <View className='local-note'>正在读取云端记录…</View>}
    {!!history.error && <View className='history-feedback'><View className='field-error'>{history.error}</View><View className='local-note'>已保留当前设备的学习记录。</View><Btn className='text-action center-action' disabled={history.loading} onClick={history.refresh}>重新读取 <Icon name='refresh' tone='brand' /></Btn></View>}
    {history.loaded && !history.error && history.items.length < history.total && <View className='library-new'><Btn className='text-action center-action' disabled={history.loading} onClick={history.loadMore}>{history.loading ? '正在读取…' : '加载更多'} <Text>({history.items.length}/{history.total})</Text></Btn></View>}
  </>
}
