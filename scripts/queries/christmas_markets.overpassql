[out:json][timeout:300];
area["ISO3166-1"="DE"][admin_level=2]->.de;
(
  nwr["name"~"Weihnachtsmarkt|Weihnachtsmärkte|Christkindl|Christkindles|Adventsmarkt|Adventmarkt|Wintermarkt|Weihnachtsdorf",i](area.de);
);
out center tags;
