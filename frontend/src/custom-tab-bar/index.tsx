/**
 * 自定义 TabBar 占位组件。
 * 小程序要求 tabBar.custom=true 时存在这个组件；实际底栏在 AppShell 中，
 * 这里返回 null，避免出现两条底栏。
 */

// 底栏继续由 AppShell 展示，保留原有外观；平台 TabBar 配置用于缓存三个主页面。
export default function CustomTabBar() { return null }
