interface ISiteMetadataResult {
  siteTitle: string;
  siteUrl: string;
  description: string;
  keywords: string;
  logo: string;
}

const data: ISiteMetadataResult = {
  siteTitle: 'Workouts Map',
  siteUrl: 'https://workouts.malanxia.com',
  logo: 'https://avatars.githubusercontent.com/malanxia?size=96',
  description: '个人跑步与健身数据看板',
  keywords: 'workouts, running, cycling, riding, roadtrip, hiking, swimming',
};

export default data;
