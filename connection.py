import pymysql

def get_connection():
    return pymysql.connect(
       host="b684u2oh6br0tri8edht-mysql.services.clever-cloud.com",
       user="u5t7k32cf43p88ci",
       database="b684u2oh6br0tri8edht",
       password="kIuENsSvvrhkEHW8jlUy",
       port=3306,
       cursorclass=pymysql.cursors.DictCursor)

#       ssl={"ssl": True},
