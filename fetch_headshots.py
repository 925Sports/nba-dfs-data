#!/usr/bin/env python3
"""Save small player headshots in this repo so the lineup builder never depends on an outside image host.

Writes:
  headshots/<slug>.webp   140px-wide headshot (transparent background), usually 3-6 KB
  headshots.json          manifest: "<normalized name>|<team>" and "<normalized name>" -> file path
  headshots/sources.json  script-only record of where each saved image came from (not loaded by the tool)

Players covered: everyone on the current DraftKings / FanDuel slates, the projection sheet,
projected starters, the live projections feed, and every current team roster.

Only missing images are downloaded. Saved images are re-checked for a newer photo at most once
every REFRESH_DAYS, and a file is rewritten only when the picture actually changed.
"""
import csv
import hashlib
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timezone

from PIL import Image

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(ROOT, "headshots")
MANIFEST = os.path.join(ROOT, "headshots.json")
SOURCES = os.path.join(OUT_DIR, "sources.json")
WIDTH = 140
REFRESH_DAYS = 14
UA = {"User-Agent": "Mozilla/5.0 (compatible; 925Sports-headshots/1.0)"}

TEAM_ALIAS = {
    "GS": "GSW", "GSW": "GSW", "NO": "NOP", "NOP": "NOP", "NY": "NYK", "NYK": "NYK",
    "SA": "SAS", "SAS": "SAS", "UTAH": "UTA", "UTA": "UTA", "WSH": "WAS", "WAS": "WAS",
    "PHO": "PHX", "BRK": "BKN", "CHO": "CHA",
}

# Known league player ids by normalized name (used to find the primary photo).
PLAYER_IDS = json.loads(r'''{"aaron gordon":"203932","aaron harrison":"1626151","aaron henry":"1630565","aaron holiday":"1628988","aaron jackson":"1628935","aaron nesmith":"1630174","aaron wiggins":"1630598","abdel nader":"1627846","ace bailey":"1642846","adam flagler":"1641745","adam mokoka":"1629690","adama bal":"1642380","adama sanogo":"1641766","aday mara":"1643530","ade murkey":"1630278","adem bona":"1641737","admiral schofield":"1629678","adou thiero":"1642876","ahmad caver":"1629958","aj dybantsa":"1643407","aj green":"1631260","aj griffin":"1631100","aj hammons":"1627773","aj johnson":"1642358","aj lawson":"1630639","ajay mitchell":"1642349","ak okereke":"1643758","al horford":"201143","alan williams":"1626210","alec peters":"1628409","aleem ford":"1630758","aleksej pokusevski":"1630197","alen smailagic":"1629346","alex antetokounmpo":"1630828","alex caruso":"1627936","alex ducas":"1642505","alex fudge":"1641788","alex karaban":"1642284","alex morales":"1631457","alex poythress":"1627816","alex reese":"1642024","alex sarr":"1642259","alex stepheson":"1627293","alexandre sarr":"1642259","alfonzo mckinnie":"1628035","alijah martin":"1642918","alize johnson":"1628993","allen graves":"1643512","allonzo trier":"1629019","alondes williams":"1631214","alperen sengun":"1630578","alpha diallo":"1643813","amari bailey":"1641735","amari williams":"1642873","amen thompson":"1641708","amida brimah":"1628578","amile jefferson":"1628518","amir coffey":"1629599","andersson garcia":"1643158","andre drummond":"203083","andre jackson":"1641748","andrew funk":"1641847","andrew harrison":"1626150","andrew nembhard":"1629614","andrew white":"1628510","andrew wiggins":"203952","anfernee simons":"1629014","angel delgado":"1629116","ante zizic":"1627790","anthony black":"1641710","anthony brown":"1626148","anthony davis":"203076","anthony edwards":"1630162","anthony gill":"1630264","anthony lamb":"1630237","anton watson":"1641817","antonio blakeney":"1628469","antonio reeves":"1641810","antonius cleveland":"1628499","anzejs pasecniks":"1628394","ariel hukporti":"1630574","armel traore":"1642422","armoni brooks":"1629717","arnoldas kulboka":"1629083","arthur kaluma":"1641751","asa newell":"1642854","ashton hagans":"1630204","ausar thompson":"1641709","austin reaves":"1630559","axel toupane":"1626253","ayo dosunmu":"1630245","baba miller":"1642394","bam adebayo":"1628389","baylor scheierman":"1631248","ben bentil":"1627791","ben moore":"1628500","ben saraf":"1642879","ben sheppard":"1641767","ben simmons":"1627732","bennedict mathurin":"1631097","bennett stirtz":"1642892","bez mbeng":"1643016","bilal coulibaly":"1641731","billy garrett":"1628656","bj johnson":"1629168","blake hinson":"1642396","blake wesley":"1631104","boban marjanovic":"1626246","bobby portis":"1626171","bobi klintman":"1641752","bogdan bogdanovic":"203992","bogoljub markovic":"1642881","bol bol":"1629626","bones hyland":"1630538","bonzie colson":"1629045","braden smith":"1643552","bradley beal":"203078","branden carlson":"1642382","branden dawson":"1626183","brandin podziemski":"1641764","brandon boston":"1630527","brandon clarke":"1629634","brandon goodwin":"1629164","brandon ingram":"1627742","brandon miller":"1641706","brandon sampson":"1629102","brandon williams":"1630314","braxton key":"1630296","brayden burries":"1643415","brian bowen":"1628968","briante weber":"1627362","brice johnson":"1627744","brice sensabaugh":"1641729","brodric thomas":"1630271","bronny james":"1642355","brook lopez":"201572","brooks barnhizer":"1642964","bruce brown":"1628971","bruce thornton":"1643570","bruno fernando":"1628981","bryce dejean jones":"1626214","bryce hopkins":"1643624","bryce mcgowens":"1631121","bryn forbes":"1627854","bub carrington":"1642267","buddy boeheim":"1631205","buddy hield":"1627741","cade cunningham":"1630595","caleb homesley":"1630258","caleb houstan":"1631216","caleb love":"1631126","caleb martin":"1628997","caleb swanigan":"1628403","caleb wilson":"1643410","cam christie":"1642353","cam reddish":"1629629","cam reynolds":"1629244","cam spencer":"1642285","cam thomas":"1630560","cam whitmore":"1641715","cameron boozer":"1643409","cameron carr":"1643418","cameron johnson":"1629661","cameron mcgriff":"1630787","cameron oliver":"1628419","cameron payne":"1626166","caris levert":"1627747","carlik jones":"1630637","carsen edwards":"1629035","carson cooper":"1643721","carter bryant":"1642868","cason wallace":"1641717","cassius stanley":"1630199","cassius winston":"1630216","cat barber":"1627760","cedi osman":"1626224","cedric coward":"1642907","chance comanche":"1628435","chandler hutchison":"1628990","chaney johnson":"1643052","charles bassey":"1629646","charles cooke":"1628429","charlie brown":"1629718","chasson randle":"1626184","chaundee brown":"1630602","chaz lanier":"1642404","cheick diallo":"1627767","chet holmgren":"1631096","chima moneke":"1631320","chimezie metu":"1629002","chinanu onuaku":"1627778","chris boucher":"1628449","chris cenac":"1643416","chris chiozza":"1629185","chris clemons":"1629598","chris duarte":"1630537","chris livingston":"1641753","chris manon":"1643024","chris mccullough":"1626191","chris silva":"1629735","chris youngblood":"1642959","christian anderson":"1643515","christian braun":"1631128","christian koloko":"1631132","christian wood":"1626174","chucky hepburn":"1642935","chuma okeke":"1629643","cj elleby":"1629604","cj huntley":"1643047","cj mccollum":"203468","cliff alexander":"1626146","clint capela":"203991","coby white":"1629632","cody martin":"1628998","cody williams":"1642262","colby jones":"1641732","cole anthony":"1630175","cole swider":"1631306","colin castleton":"1630658","collin gillespie":"1631221","collin murray boyles":"1642867","collin sexton":"1629012","cooper flagg":"1642843","corey kispert":"1630557","cormac ryan":"1642504","coty clarke":"1626262","craig porter":"1641854","craig sword":"1628591","cristiano felicio":"1626245","cui cui":"1642385","curtis jones":"1642938","daeqwon plowden":"1631342","dailyn swain":"1643517","dairis bertans":"1629541","daishen nix":"1630227","dakari johnson":"1626177","dakota mathias":"1629751","dalano banton":"1630625","dalen terry":"1631207","dalton knecht":"1642261","damian jones":"1627745","damian lillard":"203081","damion baugh":"1641878","damion lee":"1627814","damyean dotson":"1628422","dangelo russell":"1626156","daniel gafford":"1629655","daniel hamilton":"1627772","daniel ochefu":"1627849","daniel oturu":"1630187","daniel theis":"1628464","daniss jenkins":"1642450","danny wolf":"1642874","danuel house":"1627863","daquan jeffries":"1629610","dariq whitehead":"1641727","darius acuff":"1643411","darius bazley":"1629647","darius brown":"1642468","darius days":"1630620","darius garland":"1629636","daron holmes":"1641747","darrun hilliard":"1626199","darryn peterson":"1643408","daryl macon":"1629133","david duke":"1630561","david johnson":"1630525","david jones garcia":"1642357","david nwaba":"1628021","david roddy":"1631223","davion mitchell":"1630558","davon reed":"1628432","dayron sharpe":"1630549","deaaron fox":"1628368","dean wade":"1629731","deandre ayton":"1629028","deandre bembry":"1627761","deandre hunter":"1629631","deandre jordan":"201599","deanthony melton":"1629001","deividas sirvydis":"1629686","dejon jarreau":"1630610","dejounte murray":"1627749","delon wright":"1626153","demar derozan":"201942","demetrius jackson":"1627743","deng adel":"1629061","deni avdija":"1630166","dennis schroder":"203471","dennis smith":"1628372","denzel valentine":"1627756","deonte burton":"1629126","dereck lively":"1641726","dereon seabron":"1631220","derik queen":"1642852","derrick jones":"1627884","derrick walton":"1628476","derrick white":"1628401","desmond bane":"1630217","devaughn akoon purcell":"1629152","devin booker":"1626164","devin cannady":"1629962","devin carter":"1642269","devin robinson":"1628421","devin vassell":"1630170","devon dotson":"1629653","devon hall":"1628985","devontae cacok":"1629719","devonte graham":"1628984","dewan hernandez":"1629608","dexter dennis":"1641926","deyonta davis":"1627738","diamond stone":"1627754","didi louzada":"1629712","dillon brooks":"1628415","dillon jones":"1641794","dillon mitchell":"1641759","dj carton":"1630618","dj stewart":"1630597","dj wilson":"1628391","dmoi hodge":"1641793","dmytro skapintsev":"1631376","domantas sabonis":"1627734","dominick barlow":"1631230","donovan clingan":"1642270","donovan mitchell":"1628378","donovan williams":"1631495","donta hall":"1629743","donte divincenzo":"1628978","donte grantham":"1629055","dorian finney smith":"1627827","dragan bender":"1627733","drake powell":"1642962","draymond green":"203110","drew eubanks":"1629234","drew peterson":"1641809","drew timme":"1631166","dru smith":"1630696","duane washington":"1630613","duje dukan":"1626251","duncan robinson":"1629130","duop reath":"1641871","dusty hannahs":"1628605","dwayne bacon":"1628407","dylan cardwell":"1642928","dylan harper":"1642844","dylan windler":"1629685","dyson daniels":"1630700","dzanan musa":"1629058","ebuka okorie":"1643536","edmond sumner":"1628410","egor demin":"1642856","ej liddell":"1630604","elie okobo":"1629059","elijah bryant":"1629091","elijah harkless":"1641989","elijah hughes":"1630190","emanuel miller":"1641801","emanuel sharp":"1643567","emanuel terry":"1629150","emmanuel mudiay":"1626144","emoni bates":"1641734","enrique freeman":"1642402","eric mika":"1628450","eric paschall":"1629672","erik mccree":"1628571","ernest udeh":"1643640","ethan thompson":"1630679","eugene omoruyi":"1630647","evan mobley":"1630596","facundo campazzo":"1630267","felix okpara":"1643590","feron hunt":"1630624","filip petrusev":"1630196","frank jackson":"1628402","frank kaminsky":"1626163","frank mason":"1628412","frank ntilikina":"1628373","franz wagner":"1630532","fred vanvleet":"1627832","freddie gillespie":"1630273","furkan korkmaz":"1627788","gabe vincent":"1629216","gabe york":"1628221","gabriel deck":"1630466","gabriel lundberg":"1630994","garrison mathews":"1629726","gary clark":"1629109","gary payton":"1627780","gary trent":"1629018","george king":"1628994","georges niang":"1627777","georgios kalaitzakis":"1630686","georgios papagiannis":"1627834","gg jackson":"1641713","gian clavell":"1628492","giannis antetokounmpo":"203507","goga bitadze":"1629048","gradey dick":"1641711","graham ike":"1643633","grant nelson":"1641761","grant riller":"1630203","grant williams":"1629684","grayson allen":"1628960","greg brown":"1630535","guerschon yabusele":"1627824","gui santos":"1630611","hamidou diallo":"1628977","hannes steinbach":"1643419","harrison barnes":"203084","harrison ingram":"1631127","harry giles":"1628385","hassani gravett":"1629755","hayden gray":"1643060","haywood highsmith":"1629312","henri drell":"1630929","henri veesaar":"1643539","henry ellenson":"1627740","herbert jones":"1630529","hugo gonzalez":"1642864","hunter dickinson":"1630621","hunter sallis":"1642282","hunter tyson":"1641816","ibou badji":"1630641","ignas brazdeikis":"1629649","ike anigbogu":"1628387","immanuel quickley":"1630193","isaac bonga":"1629067","isaac humphries":"1629353","isaac jones":"1642403","isaac okoro":"1630171","isaiah briscoe":"1628515","isaiah collier":"1642268","isaiah crawford":"1642384","isaiah evans":"1642912","isaiah hartenstein":"1628392","isaiah hicks":"1628439","isaiah jackson":"1630543","isaiah joe":"1630198","isaiah livers":"1630587","isaiah mobley":"1630600","isaiah roby":"1629676","isaiah stevens":"1641815","isaiah stewart":"1630191","isaiah taylor":"1627819","isaiah todd":"1630225","isaiah whitehead":"1627785","isaiah wong":"1631209","ish wainright":"1630688","ivan rabb":"1628397","ivica zubac":"1627826","izaiah brockington":"1631167","izaiyah nelson":"1643593","ja morant":"1629630","jabari bird":"1628444","jabari smith":"1631095","jabari walker":"1631133","jack mcveigh":"1629098","jack white":"1631298","jackson rowe":"1642050","jacob evans":"1628980","jacob gilyard":"1631367","jacob pullen":"1626643","jacob toppin":"1631210","jacob wiley":"1628451","jaden akins":"1643022","jaden bradley":"1643558","jaden hardy":"1630702","jaden ivey":"1631093","jaden mcdaniels":"1630183","jaden springer":"1630531","jaesean tate":"1630256","jahlil okafor":"1626143","jahmai mashack":"1642942","jahmir young":"1642443","jahmius ramsey":"1630186","jahmyl telfort":"1643141","jaime echenique":"1630693","jaime jaquez":"1631170","jake laravia":"1631222","jake layman":"1627774","jakob poeltl":"1627751","jakobe walter":"1642266","jakobi gillespie":"1643551","jalen bridges":"1641779","jalen brunson":"1628973","jalen crutcher":"1630622","jalen duren":"1631105","jalen green":"1630224","jalen harris":"1630223","jalen hood schifino":"1641720","jalen johnson":"1630552","jalen jones":"1627883","jalen lecque":"1629665","jalen mcdaniels":"1629667","jalen pickett":"1629618","jalen slawson":"1641771","jalen smith":"1630188","jalen suggs":"1630591","jalen williams":"1631114","jalen wilson":"1630592","jamal cain":"1631288","jamal murray":"1627750","jamal shead":"1642347","jamaree bouyea":"1631123","jameel warney":"1627866","jamel artis":"1628503","james bouknight":"1630547","james harden":"201935","james webb":"1627821","james wiseman":"1630164","jamir watkins":"1642364","jamison battle":"1642419","jamorko pickett":"1630691","jaquori mclaughlin":"1630605","jarace walker":"1641716","jared butler":"1630215","jared harper":"1629607","jared mccain":"1642272","jared rhoden":"1631197","jared terrell":"1629123","jarell martin":"1626185","jaren jackson":"1628991","jaron blossomgame":"1628417","jaron pierre":"1643555","jarred vanderbilt":"1629020","jarrell brantley":"1629714","jarrett allen":"1628386","jarrett culver":"1629633","jarrod uthoff":"1627784","jarron cumberland":"1629600","jase richardson":"1642859","jason preston":"1630554","javin delaurier":"1629602","javon freeman liberty":"1631241","javon small":"1642914","javonte cooke":"1631451","javonte green":"1629750","javonte smart":"1630606","jawun evans":"1628393","jaxson hayes":"1629637","jay huff":"1630643","jay scrubb":"1630206","jayden quaintance":"1643519","jaylen adams":"1629121","jaylen brown":"1627759","jaylen clark":"1641740","jaylen hoard":"1629658","jaylen martin":"1641798","jaylen morris":"1628537","jaylen nowell":"1629669","jaylen sims":"1631301","jaylen wells":"1642377","jaylin galloway":"1641945","jaylin sellers":"1643637","jaylin williams":"1631119","jaylon tyson":"1642281","jaysean paige":"1629873","jayson kent":"1643257","jayson tatum":"1628369","jazian gortman":"1641789","jd davison":"1631120","jeff dowtin":"1630288","jemerrio jones":"1629203","jerami grant":"203924","jeremiah fears":"1642847","jeremiah martin":"1629725","jeremiah robinson earl":"1630526","jeremy sochan":"1631110","jerian grant":"1626170","jericho sims":"1630579","jermaine samuels":"1631257","jerome robinson":"1629010","jesse edwards":"1642399","jett howard":"1641724","jevon carter":"1628975","jimmy butler":"202710","jj obrien":"1626266","joan beringer":"1642866","jock landale":"1629111","joe chealey":"1629147","joe wieskamp":"1630580","joe young":"1626202","joel ayayi":"1630555","joel bolomboy":"1627762","joel embiid":"203954","john butler":"1631219","john collins":"1628381","john konchar":"1629723","john poulakidas":"1642967","john tonje":"1642910","johnathan motley":"1628405","johnathan williams":"1629140","johni broome":"1641780","johnny davis":"1631098","johnny furphy":"1642277","johnny juzang":"1630548","jon teske":"1630257","jonah bolden":"1628413","jonathan gibson":"1626780","jonathan isaac":"1628371","jonathan kuminga":"1630228","jonathan mogbo":"1642367","jontay porter":"1629007","jordan bell":"1628395","jordan bone":"1629648","jordan clarkson":"203903","jordan ford":"1630259","jordan goodwin":"1630692","jordan hall":"1631160","jordan hawkins":"1641722","jordan loyd":"1628070","jordan mclaughlin":"1629162","jordan mickey":"1626175","jordan miller":"1641757","jordan nwora":"1629670","jordan poole":"1629673","jordan schakel":"1630648","jordan sibert":"1626296","jordan walsh":"1641775","jose alvarado":"1630631","josh christopher":"1630528","josh dix":"1643717","josh giddey":"1630581","josh gray":"1627982","josh green":"1630182","josh hall":"1630221","josh hart":"1628404","josh jackson":"1628367","josh minott":"1631169","josh oduro":"1642490","josh okogie":"1629006","josh reaves":"1629729","josh richardson":"1626196","joshua jefferson":"1643538","joshua primo":"1630563","jp macura":"1629122","jrue holiday":"201950","jt thor":"1630550","juan toscano anderson":"1629308","juancho hernangomez":"1627823","jules bernard":"1631262","julian champagnie":"1630577","julian phillips":"1641763","julian reese":"1642882","julian strawther":"1631124","julian washburn":"1627395","julius randle":"203944","justin anderson":"1626147","justin champagnie":"1630551","justin edwards":"1642348","justin jackson":"1628382","justin james":"1629713","justin lewis":"1631171","justin minaya":"1631303","justin patton":"1628383","justin robinson":"1629620","justin wright foreman":"1629625","justise winslow":"1626159","jusuf nurkic":"203994","juwan morgan":"1629752","kadary richmond":"1642955","kadeem allen":"1628443","kai jones":"1630539","kaiser gates":"1629232","kam jones":"1642880","karim lopez":"1643510","karim mane":"1630211","karl anthony towns":"1626157","karlo matkovic":"1631255","kasparas jakucionis":"1642857","kawhi leonard":"202695","kay felder":"1627770","keaton wagler":"1643413","keaton wallace":"1630811","keegan murray":"1631099","keifer sykes":"1626208","keion brooks":"1631232","keita bates diop":"1628966","kelan martin":"1629103","keldon johnson":"1629640","kelel ware":"1642276","keljin blevins":"1629833","kelly oubre":"1626162","kendall brown":"1631112","kendrick nunn":"1629134","kennedy chandler":"1631113","kenneth lofton":"1631254","kenny wooten":"1629624","kenrich williams":"1629026","kentavious caldwell pope":"203484","keon ellis":"1631165","keon johnson":"1630553","keshad johnson":"1642352","keshon gilbert":"1642933","kessler edwards":"1630556","kevin durant":"201142","kevin hervey":"1628987","kevin huerter":"1628989","kevin knox":"1628995","kevin mccullar":"1641755","kevin pangos":"1630698","kevin porter":"1629645","kevon harris":"1630284","kevon looney":"1626172","keyontae johnson":"1641749","keyonte george":"1641718","khalifa diop":"1631215","khaman maluach":"1642863","khris middleton":"203114","khyri thomas":"1629017","killian hayes":"1630165","killian tillie":"1629681","kingston flemings":"1643412","kira lewis":"1630184","kj martin":"1630231","kj simpson":"1642354","klay thompson":"202691","koa peat":"1643520","kobe brown":"1641738","kobe bufkin":"1641723","kobe sanders":"1642920","kobi simmons":"1628424","koby brea":"1642886","kon knueppel":"1642851","kostas antetokounmpo":"1628961","kris dunn":"1627739","kris murray":"1631200","kristaps porzingis":"204001","ky bowman":"1629065","kylan boswell":"1643573","kyle alexander":"1629734","kyle anderson":"203937","kyle collinsworth":"1627858","kyle filipowski":"1642271","kyle guy":"1629657","kyle kuzma":"1628398","kyle wiltjer":"1627787","kylor kelley":"1630283","kyrie irving":"202681","kyshawn george":"1642273","kz okpala":"1629644","labaron philon":"1642889","lachlan olbrich":"1642950","lamar stevens":"1630205","lamelo ball":"1630163","landry shamet":"1629013","larry nance":"1626204","lauri markkanen":"1628374","lawson lovering":"1643133","leaky black":"1641778","leandro bolmaro":"1630195","lebron james":"2544","leonard miller":"1631159","lester quinones":"1631311","liam mcneeley":"1642862","liam robbins":"1641857","lindell wigginton":"1629623","lindy waters":"1630322","lj cryer":"1643018","london perrantes":"1628506","lonnie walker":"1629022","lonzo ball":"1628366","louis king":"1629663","luca vildoza":"1630492","lucas williamson":"1631351","luguentz dort":"1629652","luis montero":"1626242","luka doncic":"1629029","luka garza":"1630568","luka samanic":"1629677","luke kennard":"1628379","luke kornet":"1628436","luke travers":"1631247","mac mcclung":"1630644","malachi flynn":"1630201","malachi richardson":"1627781","malachi smith":"1641869","malaki branham":"1631103","malcolm brogdon":"1627763","malcolm cazalon":"1630608","malcolm delaney":"1627098","malcolm hill":"1630792","malcolm miller":"1626259","malevy leons":"1642502","malik beasley":"1627736","malik dia":"1643738","malik fitts":"1630238","malik monk":"1628370","malik newman":"1629005","malik williams":"1642013","maliq brown":"1643576","mamadi diakite":"1629603","mangok mathiang":"1628493","maozinha pereira":"1641970","marcelo huertas":"1626273","marcus bagley":"1630542","marcus derrickson":"1629094","marcus garrett":"1630585","marcus georges hunt":"1627875","marcus paige":"1627779","marcus sasser":"1631204","marcus smart":"203935","marial shayok":"1629621","mario hezonja":"1626209","marjon beauchamp":"1630699","mark sears":"1641813","mark williams":"1631109","markelle fultz":"1628365","marko guduric":"1629741","marko simonovic":"1630250","markquis nowell":"1641806","markus howard":"1630210","marques bolden":"1629716","marquese chriss":"1627737","marshall plumlee":"1627850","marvin bagley":"1628963","mason jones":"1630222","matas buzelis":"1641824","matisse thybulle":"1629680","matt costello":"1627856","matt hurt":"1630562","matt mooney":"1629760","matt ryan":"1630346","matt thomas":"1629744","matt williams":"1628475","maurice ndour":"1626254","max christie":"1631108","max shulga":"1642917","max strus":"1629622","maxi kleber":"1628467","maxime raynaud":"1642875","maxwell lewis":"1641721","mckinley wright":"1630593","meleek thomas":"1643509","melvin frazier":"1628982","mfiondu kabengele":"1629662","micah peavy":"1642877","micah potter":"1630695","michael ajayi":"1642369","michael foster":"1630701","michael frazier":"1626187","michael gbinije":"1627771","michael porter":"1629008","mikal bridges":"1628969","mike conley":"201144","mike james":"1628455","mike tobey":"1627861","mikel brown":"1643414","miles bridges":"1628970","miles kelly":"1642939","miles mcbride":"1630540","miles norris":"1641936","milos teodosic":"1628462","milton doyle":"1628495","mindaugas kuzminskas":"1627851","mitchell creek":"1628249","mitchell robinson":"1629011","miye oni":"1629671","mj walker":"1630640","mo bamba":"1628964","mohamed diawara":"1642885","monte morris":"1628420","montrezl harrell":"1626149","morez johnson":"1643516","moritz wagner":"1629021","moses brown":"1629650","moses moody":"1630541","moses wright":"1630589","mouhamadou gueye":"1631338","mouhamed gueye":"1631243","moussa cisse":"1630619","moussa diabate":"1631217","mychal mulder":"1628539","myke henry":"1627988","myles powell":"1629619","myles turner":"1626167","myron gardner":"1642066","naeqwan tomlin":"1641772","naji marshall":"1630230","nassir little":"1629642","nate ament":"1643417","nate bittle":"1642927","nate darling":"1630268","nate hinton":"1630207","nate williams":"1631466","nathan knight":"1630233","nathan mensah":"1641877","naz mitrou long":"1628513","naz reid":"1629675","neemias queta":"1629674","nfaly dante":"1642368","nic claxton":"1629651","nick martinelli":"1643568","nick richards":"1630208","nick smith":"1641733","nickeil alexander walker":"1629638","nico mannion":"1630185","nicolas brussino":"1627852","nicolas laprovittola":"1627879","nicolo melli":"1629740","nigel hayes davis":"1628502","nigel williams goss":"1628430","nikola jokic":"203999","nikola jovic":"1631107","nikola topic":"1642260","nikola vucevic":"202696","nique clifford":"1642363","noa essengue":"1642855","noah clowney":"1641730","noah penda":"1642869","nolan traore":"1642849","norchad omier":"1641807","norman powell":"1626181","obi toppin":"1630167","ochai agbaji":"1630534","og anunoby":"1628384","okaro white":"1627855","olivier maxence prosper":"1641765","olivier sarr":"1630846","omari spellman":"1629016","omer yurtseven":"1630209","onuralp bitim":"1641931","onyeka okongwu":"1630168","orlando robinson":"1631115","oscar tshiebwe":"1631131","oshae brissett":"1629052","oso ighodaro":"1642345","otega oweh":"1642923","ousmane dieng":"1631172","pacome dadiet":"1642359","paolo banchero":"1631094","paris bass":"1628238","pascal siakam":"1627783","pat connaughton":"1626192","pat spencer":"1630311","patricio garino":"1627868","patrick baldwin":"1631116","patrick mccaw":"1627775","patrick williams":"1630172","paul george":"202331","paul reed":"1630194","paul watson":"1628778","paul zipser":"1627835","payton pritchard":"1630202","payton sandfort":"1642362","pelle larsson":"1641796","pete nance":"1631250","petr cornelie":"1627822","peyton watson":"1631212","phillip wheeler":"1630762","pj dozier":"1628408","pj hall":"1641790","pj washington":"1629023","precious achiuwa":"1630173","quadir copeland":"1643595","quentin grimes":"1629656","quenton jackson":"1631245","quincy olivari":"1642439","quinn cook":"1626188","quinndary weatherspoon":"1629683","quinten post":"1642366","raiquan gray":"1630564","rakeem christmas":"1626176","rashad vaughn":"1626173","rasheer fleming":"1642853","rawle alkins":"1628959","ray spalding":"1629034","rayan rupert":"1641712","rayj dennis":"1642484","rayjon tucker":"1629730","reece beekman":"1641736","reed sheppard":"1642263","reggie perry":"1629617","richaun holmes":"1626158","ricky council":"1641741","riley minix":"1642434","rj barrett":"1629628","rj hampton":"1630181","rj hunter":"1626154","rob dillingham":"1642265","rob edwards":"1630306","robert franks":"1629606","robert williams":"1629057","robert woodard":"1630218","rocco zikarsky":"1642911","rodions kurucs":"1629066","rodney purvis":"1628681","romeo langford":"1629641","ron baker":"1627758","ron harper":"1631199","ronald holland":"1641842","rondae hollis jefferson":"1626178","royce oneale":"1626220","ruben nembhard":"1630612","rudy gobert":"203497","rui hachimura":"1629060","ryan arcidiacono":"1627853","ryan broekhoff":"1629151","ryan conwell":"1643553","ryan dunn":"1642346","ryan kalkbrenner":"1641750","ryan nembhard":"1642948","ryan rollins":"1631157","saben lee":"1630240","saddiq bey":"1630180","salah mejri":"1626257","sam dekker":"1626155","sam hauser":"1630573","sam merrill":"1630241","sandro mamukelashvili":"1630572","santi aldama":"1630583","sasha vezenkov":"1628426","scoot henderson":"1630703","scottie barnes":"1630567","scottie lewis":"1630575","scotty pippen":"1630590","sean mcdermott":"1630253","sean pedulla":"1642951","sekou doumbouya":"1629635","semi ojeleye":"1628400","sergio de larrea":"1643547","seth lundy":"1641754","shaedon sharpe":"1631101","shai gilgeous alexander":"1628983","shake milton":"1629003","shamorie ponds":"1629044","shaq buchanan":"1629783","shaquille harrison":"1627885","sharife cooper":"1630536","shawn long":"1627848","sheldon mac":"1627815","sidy cissoko":"1631321","simone fontecchio":"1631323","sindarius thornwell":"1628414","sion james":"1642883","skal labissiere":"1627746","skylar mays":"1630219","spencer jones":"1642461","stanley johnson":"1626169","stanley umude":"1630649","stanton kidd":"1629742","stephen curry":"201939","stephen zimmerman":"1627757","stephon castle":"1642264","sterling brown":"1628425","steven adams":"203500","svi mykhailiuk":"1629004","tacko fall":"1629605","taelon peter":"1643007","tahjere mccall":"1628769","talen horton tucker":"1629659","taran armstrong":"1642379","tari eason":"1631106","tarik biberovic":"1641844","tarik phillip":"1629341","tariq owens":"1629745","tarris reed":"1643542","taurean prince":"1627752","taylor hendricks":"1641707","taze moore":"1631386","terance mann":"1629611","terence davis":"1629056","terquavion smith":"1631173","terrance ferguson":"1628390","terrence shannon":"1630545","terry rozier":"1626179","terry taylor":"1630678","theo maledon":"1630177","theo pinson":"1629033","thomas bryant":"1628418","thomas sorber":"1642850","thomas welsh":"1629118","thon maker":"1627748","tidjane salaun":"1642275","tim hardaway":"203501","tim quarterman":"1627817","timmy allen":"1641851","timothe luwawu cabarrot":"1627789","tj leaf":"1628388","tj mcconnell":"204456","tobe awaka":"1643591","tobi lawal":"1643588","tobias harris":"202699","toby okani":"1643253","tolu smith":"1642449","tony bradley":"1628396","torrey craig":"1628470","tosan evbuomwan":"1641787","toumani camara":"1641739","trae young":"1629027","trayce jackson davis":"1631218","trayvon palmer":"1629309","tre donaldson":"1643621","tre johnson":"1642848","tre jones":"1630200","tre mann":"1630544","tremont waters":"1629682","trendon watford":"1630570","trent forrest":"1630235","trentyn flowers":"1642280","trevelin queen":"1630243","treveon graham":"1626203","trevon bluiett":"1629129","trevon brazile":"1642350","trevon duval":"1628979","trevon scott":"1630286","trevor hudgins":"1631309","trevor keels":"1631211","trey alexander":"1641725","trey jemison":"1641998","trey lyles":"1626168","trey murphy":"1630530","tristan da silva":"1641783","tristan enaruna":"1642400","tristan vukcevic":"1641774","tristen newton":"1641803","troy brown":"1628972","troy caupain":"1628505","troy williams":"1627786","ty jerome":"1629660","ty shon alexander":"1630234","tyler bey":"1630189","tyler bilodeau":"1643548","tyler burton":"1631174","tyler cavanaugh":"1628463","tyler cook":"1629076","tyler davis":"1629093","tyler dorsey":"1628416","tyler hall":"1629788","tyler herro":"1629639","tyler kolek":"1642278","tyler lydon":"1628399","tyler nickel":"1643589","tyler smith":"1641890","tyler ulis":"1627755","tyrell terry":"1630179","tyrese haliburton":"1630169","tyrese martin":"1631213","tyrese maxey":"1630178","tyrese proctor":"1642878","tyrone wallace":"1627820","tyson etienne":"1630623","tyty washington":"1631102","tyus jones":"1626145","udoka azubuike":"1628962","ugonna onyenso":"1642391","ulrich chomche":"1642279","usman garuba":"1630586","vernon carey":"1630176","vic law":"1629724","victor wembanyama":"1641705","vince williams":"1631246","vincent edwards":"1629053","vincent hunter":"1626205","vincent poirier":"1629738","vit krejci":"1630249","vj edgecombe":"1642845","vladislav goldin":"1642884","vlatko cancar":"1628427","wade baldwin":"1627735","walker kessler":"1631117","walt lemon":"1627215","walter clayton":"1642383","wayne selden":"1627782","wendell carter":"1628976","wendell moore":"1631111","wenyen gabriel":"1629117","wes iwundu":"1628411","will magnay":"1630266","will richard":"1642954","will riley":"1642860","william howard":"1629739","willie cauley stein":"1626161","willy hernangomez":"1626195","xavier cooks":"1641645","xavier moon":"1629875","xavier rathan mayes":"1628504","xavier sneed":"1630270","xavier tillman":"1630214","yang hansen":"1642905","yanic konan niederhauser":"1642949","yante maten":"1628999","yaxel lendeborg":"1642865","yogi ferrell":"1627812","yuki kawamura":"1642530","yuri collins":"1641879","yuta watanabe":"1629139","yves missi":"1642274","yves pons":"1630582","zaccharie risacher":"1642258","zach collins":"1628380","zach edey":"1641744","zach lavine":"203897","zach lofton":"1629155","zach norvell":"1629668","zavier simpson":"1630285","zeke nnaji":"1630192","zhaire smith":"1629015","zhou qi":"1627753","ziaire williams":"1630533","zion williamson":"1629627","zuby ejiofor":"1643544","zylan cheatham":"1629597","zyon pullin":"1642389"}''')
# md5 of the generic silhouette returned when a player has no photo.
PLACEHOLDER_MD5 = {"7475ba9619305909d7998dd9dba02481"}


def norm_team(t):
    t = str(t or "").strip().upper()
    return TEAM_ALIAS.get(t, t)


def base_key(name):
    """Same normalization as liveFeedBaseKey() in index.html."""
    s = str(name or "").lower().replace(".", "").replace("'", "").replace("\u2019", "").replace("-", " ")
    s = re.sub(r"\s+", " ", s).strip()
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", " ", s)
    s = re.sub(r"[^a-z ]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def slugify(key):
    return re.sub(r"[^a-z0-9]+", "-", key).strip("-") or "player"


def fetch(url, timeout=25, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
        except Exception as e:  # network hiccup
            last = e
        time.sleep(1.5 * (i + 1))
    print("  fetch failed:", url.split("/")[2], type(last).__name__)
    return None


def read_csv(name):
    path = os.path.join(ROOT, name)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read_json(name):
    path = os.path.join(ROOT, name)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def collect_players():
    """Return dict (base, team) -> display name, plus slate image urls by (base, team)."""
    players = {}
    slate_img = {}

    def add(name, team):
        b = base_key(name)
        if b:
            players.setdefault((b, norm_team(team)), str(name).strip())

    for r in read_csv("players.csv"):
        add(r.get("Player Name"), r.get("Team"))
        u = (r.get("Player Image") or "").strip()
        if "/players/" in u:
            slate_img.setdefault((base_key(r.get("Player Name")), norm_team(r.get("Team"))), u)
    for r in read_csv("drafttable.csv"):
        add(r.get("Player Name"), r.get("Team"))
        u = (r.get("Player Image") or "").strip()
        if "/players/" in u:
            slate_img.setdefault((base_key(r.get("Player Name")), norm_team(r.get("Team"))), u)
    for r in read_csv("nba_stats.csv"):
        add(r.get("Player Name"), r.get("Team"))
        u = (r.get("Headshot URL") or "").strip()
        if "/players/" in u:
            slate_img.setdefault((base_key(r.get("Player Name")), norm_team(r.get("Team"))), u)
    for r in read_csv("projected_starters.csv"):
        add(r.get("Player Name"), r.get("Team"))
    fd = read_json("fanduel_nba_projections.json") or {}
    for v in (fd.get("players") or {}).values():
        info = v.get("info") or {}
        add(info.get("player"), info.get("team"))
    feed = read_json("projections_feed.json") or {}
    for v in (feed.get("players") or {}).values():
        add(v.get("name"), v.get("team"))
    return players, slate_img


def collect_rosters():
    """Current team rosters from a public roster listing. Returns
    {(base, team): {"name", "alt_url"}} and a name -> set(teams) map."""
    out = {}
    raw = fetch("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams")
    if not raw:
        print("Roster listing unavailable; continuing with slate players only.")
        return out
    try:
        teams = [t["team"] for t in json.loads(raw)["sports"][0]["leagues"][0]["teams"]]
    except Exception:
        return out
    for t in teams:
        raw = fetch("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/%s/roster" % t["id"])
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        team = norm_team(t.get("abbreviation"))
        for a in data.get("athletes") or []:
            name = a.get("fullName") or a.get("displayName") or ""
            b = base_key(name)
            if not b:
                continue
            hs = (a.get("headshot") or {}).get("href") or ""
            out[(b, team)] = {"name": name, "alt_url": hs}
    return out


def primary_url(pid):
    return "https://cdn.nba.com/headshots/nba/latest/260x190/%s.png" % pid


def image_ok(data):
    if not data or len(data) < 800:
        return None
    if hashlib.md5(data).hexdigest() in PLACEHOLDER_MD5:
        return None
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        return im.convert("RGBA")
    except Exception:
        return None


def looks_blank(im):
    # Fully transparent or single-color images are not real photos.
    alpha = im.getchannel("A")
    if alpha.getextrema()[1] < 16:
        return True
    colors = im.convert("RGB").getcolors(maxcolors=64)
    return colors is not None and len(colors) < 8


def encode(im):
    w = WIDTH
    h = max(1, round(im.height * w / im.width))
    small = im.resize((w, h), Image.LANCZOS)
    buf = io.BytesIO()
    small.save(buf, "WEBP", quality=78, method=6)
    return buf.getvalue()


def pixel_sig(path_or_bytes):
    try:
        im = Image.open(path_or_bytes if not isinstance(path_or_bytes, bytes) else io.BytesIO(path_or_bytes)).convert("RGBA")
        return hashlib.md5(im.tobytes()).hexdigest()
    except Exception:
        return ""


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    force = "--force" in sys.argv
    players, slate_img = collect_players()
    rosters = collect_rosters()
    for k, v in rosters.items():
        players.setdefault(k, v["name"])
    print("players to cover:", len(players), "(rosters:", len(rosters), ")")

    try:
        sources = json.load(open(SOURCES, encoding="utf-8"))
    except Exception:
        sources = {}
    old_manifest = read_json("headshots.json") or {}
    old_players = old_manifest.get("players") or {}

    # name -> set of teams, to decide whether a bare-name key is unambiguous
    teams_by_name = {}
    for (b, t) in players:
        teams_by_name.setdefault(b, set()).add(t)

    manifest_players = {}
    manifest_names = {}
    aliases = {}
    used_files = {}
    stats = {"kept": 0, "downloaded": 0, "refreshed": 0, "missing": 0}
    missing = []
    now = time.time()

    def file_for(b, t):
        slug = slugify(b)
        # Same name on two teams: add the team to the file name.
        if len(teams_by_name.get(b, ())) > 1 and t:
            slug = slug + "-" + t.lower()
        return "headshots/%s.webp" % slug

    for (b, t) in sorted(players):
        key = b + "|" + t
        rel = old_players.get(key) or file_for(b, t)
        if not rel.startswith("headshots/"):
            rel = file_for(b, t)
        path = os.path.join(ROOT, rel)
        rec = sources.get(key) or {}
        have = os.path.exists(path)
        stale = force or (now - float(rec.get("checked", 0))) > REFRESH_DAYS * 86400

        candidates = []
        pid = PLAYER_IDS.get(b)
        if pid:
            candidates.append(("p", primary_url(pid)))
        alt = (rosters.get((b, t)) or {}).get("alt_url")
        if not alt:
            # roster team can differ from slate team after a trade; try any roster entry with this name
            for (rb, rt), rv in rosters.items():
                if rb == b and rv.get("alt_url"):
                    alt = rv["alt_url"]
                    break
        if alt:
            candidates.append(("a", alt))
        if slate_img.get((b, t)):
            candidates.append(("s", slate_img[(b, t)]))

        if have and not stale:
            stats["kept"] += 1
        else:
            got = None
            for tag, url in candidates:
                im = image_ok(fetch(url))
                if im is None or looks_blank(im):
                    continue
                got = (tag, im)
                break
            if got:
                data = encode(got[1])
                if have and pixel_sig(path) == pixel_sig(data):
                    stats["kept"] += 1
                else:
                    with open(path, "wb") as f:
                        f.write(data)
                    stats["refreshed" if have else "downloaded"] += 1
                rec = {"src": got[0], "checked": int(now)}
            elif have:
                stats["kept"] += 1
                rec = dict(rec, checked=int(now))
            else:
                rec = dict(rec, checked=int(now))
        sources[key] = rec
        if os.path.exists(path):
            manifest_players[key] = rel
            used_files[rel] = True
        else:
            stats["missing"] += 1
            missing.append(players[(b, t)] + " (" + t + ")")

    # Bare-name keys: only when the name maps to one saved file.
    files_by_name = {}
    for key, rel in manifest_players.items():
        b = key.rsplit("|", 1)[0]
        files_by_name.setdefault(b, set()).add(rel)
    for b, rels in files_by_name.items():
        if len(rels) == 1:
            manifest_names[b] = next(iter(rels))

    # Slate spelling variants (e.g. a shortened first name) that share a team and slate image
    # with a saved player are mapped to that player's file.
    img_owner = {}
    for k, u in slate_img.items():
        img_owner.setdefault((u, k[1]), set()).add(k)
    for k, u in slate_img.items():
        if k[0] in manifest_names or (k[0] + "|" + k[1]) in manifest_players:
            continue
        owners = [o for o in img_owner.get((u, k[1]), ()) if (o[0] + "|" + o[1]) in manifest_players]
        if len({manifest_players[o[0] + "|" + o[1]] for o in owners}) == 1:
            aliases[k[0] + "|" + k[1]] = manifest_players[owners[0][0] + "|" + owners[0][1]]

    # Spelling variants on the same team (shortened first name, or a dropped second
    # surname): match when exactly one saved player on that team shares the first
    # initial and one name part.
    saved_by_team = {}
    for key, rel in manifest_players.items():
        b, t = key.rsplit("|", 1)
        saved_by_team.setdefault(t, []).append((b, rel))
    for (b, t), disp in players.items():
        key = b + "|" + t
        if key in manifest_players or key in aliases or b in manifest_names:
            continue
        parts = b.split()
        if len(parts) < 2:
            continue
        hits = set()
        for sb, rel in saved_by_team.get(t, []):
            sp = sb.split()
            if len(sp) < 2 or sp[0][:1] != parts[0][:1]:
                continue
            if sp[-1] == parts[-1] or parts[-1] in sp[1:] or sp[-1] in parts[1:]:
                hits.add(rel)
        if len(hits) == 1:
            aliases[key] = next(iter(hits))

    # Keep entries for players no longer on a slate/roster if their file still exists,
    # so saved builds and older slates keep their photos.
    for key, rel in old_players.items():
        if key not in manifest_players and os.path.exists(os.path.join(ROOT, rel)):
            manifest_players[key] = rel
    for b, rel in (old_manifest.get("names") or {}).items():
        if b not in manifest_names and os.path.exists(os.path.join(ROOT, rel)):
            manifest_names[b] = rel

    manifest = {
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len({v for v in manifest_players.values()}),
        "players": dict(sorted(manifest_players.items())),
        "names": dict(sorted(manifest_names.items())),
        "aliases": dict(sorted(aliases.items())),
    }
    prev_cmp = {k: old_manifest.get(k) for k in ("players", "names", "aliases", "count")}
    new_cmp = {k: manifest.get(k) for k in ("players", "names", "aliases", "count")}
    if prev_cmp != new_cmp or not os.path.exists(MANIFEST):
        with open(MANIFEST, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, separators=(",", ":"), sort_keys=False)
            f.write("\n")
    with open(SOURCES, "w", encoding="utf-8") as f:
        json.dump(dict(sorted(sources.items())), f, indent=0, sort_keys=True)
        f.write("\n")

    files = [f for f in os.listdir(OUT_DIR) if f.endswith(".webp")]
    total = sum(os.path.getsize(os.path.join(OUT_DIR, f)) for f in files)
    sizes = sorted(os.path.getsize(os.path.join(OUT_DIR, f)) for f in files)
    print("images:", len(files), "total %.2f MB" % (total / 1e6),
          ("median %.1f KB" % (sizes[len(sizes) // 2] / 1e3)) if sizes else "")
    print("stats:", stats)
    print("manifest keys:", len(manifest_players), "names:", len(manifest_names), "aliases:", len(aliases))
    if missing:
        print("missing (%d):" % len(missing), "; ".join(missing))


if __name__ == "__main__":
    main()
