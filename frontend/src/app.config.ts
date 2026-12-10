/**
 * 应用级配置：页面列表、自定义导航栏与平台 TabBar。
 * H5 没有原生 TabBar，底栏由 AppShell 统一渲染；小程序这里配置 custom TabBar 以缓存三个主页面。
 */

export default defineAppConfig({
  // 页面顺序不影响路由，但所有页面都必须在这里注册。
  pages: ['pages/index/index', 'pages/quiz/index', 'pages/report/index', 'pages/library/index', 'pages/profile/index', 'pages/knowledge/index'],
  window: { navigationStyle: 'custom', backgroundColor: '#fff9f5', navigationBarTextStyle: 'black' },
  ...(process.env.TARO_ENV === 'weapp' ? {
    usingComponents: {},
    // 小程序端启用 custom TabBar：真正的外观在 AppShell，平台层只负责页面缓存与切换。
    tabBar: {
      custom: true,
      color: '#626a75', selectedColor: '#c6531a', backgroundColor: '#fff9f5',
      list: [
        { pagePath: 'pages/index/index', text: '闯关' },
        { pagePath: 'pages/library/index', text: '题库' },
        { pagePath: 'pages/profile/index', text: '我的' },
      ],
    },
  } : {}),
})
