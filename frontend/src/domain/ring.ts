/**
 * 正确率圆环的几何计算。
 * 单独抽成纯函数便于测试：输入画布尺寸和 0-100 的正确率，输出圆心/半径/起止角。
 */

// 以短边为基准：半径占 34/80，线宽占 6/80；从 12 点方向开始顺时针画。
export function ringGeometry(width: number, height: number, accuracy: number) {
  if (![width, height, accuracy].every(Number.isFinite) || width <= 0 || height <= 0 || accuracy < 0 || accuracy > 100) {
    throw new Error('圆环尺寸或正确率无效。')
  }
  const size = Math.min(width, height)
  const start = -Math.PI / 2
  return { cx: width / 2, cy: height / 2, radius: size * 34 / 80, lineWidth: size * 6 / 80,
    start, end: start + Math.PI * 2 * accuracy / 100 }
}
