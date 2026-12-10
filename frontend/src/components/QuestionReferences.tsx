/**
 * 单题的参考来源展示。
 * 只展示与该题关联的来源；文档来源显示页码/片段，网页来源可复制链接。
 */

import { useState } from 'react'
import Taro from '@tarojs/taro'
import { Text, View } from '@tarojs/components'
import type { Quiz } from '../domain/types'
import { Btn } from './common'

// 没有引用时按生成模式给出不同说明，明确“模型兜底”与“未保存来源”的区别。
export default function QuestionReferences({ quiz, questionId }: { quiz: Quiz; questionId: string }) {
  const [expanded, setExpanded] = useState(false)
  const reference = quiz.reference
  if (!reference) return <View className='reference-empty'>{quiz.generation?.mode === 'model_fallback' ? '模型生成，未依据文档或联网资料核实' : '本次记录未保存参考来源'}</View>
  // 从题库的题目-来源关联里找到当前题，再按 id 过滤出要展示的来源。
  const ids = reference.question_sources.find(item => item.question_id === questionId)?.source_ids || []
  const sources = reference.sources.filter(source => ids.includes(source.id))
  async function copy(url: string) {
    try { await Taro.setClipboardData({ data: url }) }
    catch { void Taro.showToast({ title: '复制未完成，请重试', icon: 'none' }) }
  }
  return <View className='question-references'>
    <Btn className='reference-toggle' onClick={() => setExpanded(!expanded)}>{expanded ? '收起参考来源' : `查看参考来源（${sources.length}）`}</Btn>
    {expanded && <View className='reference-list'><View className='reference-time'>资料准备于 {new Date(reference.retrieved_at).toLocaleString('zh-CN')}</View>
      {sources.map(source => <View className='reference-card' key={source.id}>
        <View className='reference-title'>{source.title}</View>
        <View className='reference-meta'>{source.kind === 'document' ? `私有文档${source.page ? ` · 第 ${source.page} 页` : ''} · 片段 ${source.chunk_id}` : source.kind === 'user_text' ? '用户提供的资料 · 未独立联网核实' : source.published_at ? `发布日期：${source.published_at.slice(0, 10)}` : '发布日期未提供'}</View>
        <Text className='reference-excerpt' selectable>{source.excerpt}</Text>
        {source.url && <><Text className='reference-url' selectable>{source.url}</Text><Btn className='reference-copy' onClick={() => void copy(source.url!)}>复制来源链接</Btn></>}
      </View>)}
    </View>}
  </View>
}
